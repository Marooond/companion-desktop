//! Companion's browser helper host.
//!
//! Chrome or Edge starts this when Companion's extension connects (native messaging). It does one
//! job: relay length-prefixed JSON frames between the extension (stdin/stdout) and the running core
//! (two named pipes, one each way). It never reads or changes what it relays.
//!
//! Safety:
//! - Only Companion's own extension may start it: any other caller origin is refused.
//! - The pipe's name is random per run of the core and kept in the user's own app-data folder, so
//!   no other account can guess it or stand in for the core; the core also checks it's talking to
//!   this program.
//! - Nothing is written to disk, and it costs no CPU while waiting.

use std::fs::{File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

/// The extension's ID, fixed by the public key in its manifest.
const ALLOWED_ORIGINS: &[&str] = &["chrome-extension://nobdbpbigehahabefiejfdnndfajmpcm/"];

/// Chrome refuses a message from the host over 1 MB, and sends at most 64 MiB to it.
const MAX_TO_BROWSER: usize = 1024 * 1024;
const MAX_FROM_BROWSER: usize = 64 * 1024 * 1024;
/// The core's frames are small requests; its replies to the browser are capped the same way.
const MAX_FROM_CORE: usize = MAX_TO_BROWSER;

const RETRY: Duration = Duration::from_secs(2);

// ------------------------------------------------------------------ framing

/// Reads one frame: a 4-byte little-endian length, then that many bytes. `None` at a clean end.
pub fn read_frame<R: Read>(r: &mut R, max: usize) -> io::Result<Option<Vec<u8>>> {
    let mut len = [0u8; 4];
    let mut got = 0;
    while got < 4 {
        let n = r.read(&mut len[got..])?;
        if n == 0 {
            return if got == 0 {
                Ok(None)
            } else {
                Err(io::Error::new(io::ErrorKind::UnexpectedEof, "cut off in a frame's length"))
            };
        }
        got += n;
    }
    let n = u32::from_le_bytes(len) as usize;
    if n > max {
        return Err(io::Error::new(io::ErrorKind::InvalidData, format!("frame of {n} bytes is over {max}")));
    }
    let mut buf = vec![0u8; n];
    r.read_exact(&mut buf)?;
    Ok(Some(buf))
}

pub fn write_frame<W: Write>(w: &mut W, data: &[u8]) -> io::Result<()> {
    let n = u32::try_from(data.len())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "frame too big"))?;
    w.write_all(&n.to_le_bytes())?;
    w.write_all(data)?;
    w.flush()
}

// ------------------------------------------------------------------ checks

pub fn origin_allowed(origin: Option<&str>) -> bool {
    matches!(origin, Some(o) if ALLOWED_ORIGINS.contains(&o))
}

/// The pipe name the core wrote: letters, digits and dashes only, so it can't point elsewhere.
pub fn pipe_name(text: &str) -> Option<String> {
    let name = text.trim();
    let ok = (8..=80).contains(&name.len()) && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-');
    ok.then(|| format!(r"\\.\pipe\{name}"))
}

fn json_escape(s: &str) -> String {
    s.chars()
        .flat_map(|c| match c {
            '"' => "\\\"".chars().collect::<Vec<_>>(),
            '\\' => "\\\\".chars().collect(),
            c if (c as u32) < 0x20 => format!("\\u{:04x}", c as u32).chars().collect(),
            c => vec![c],
        })
        .collect()
}

// ------------------------------------------------------------------ talking to the core

fn pipe_file() -> Option<PathBuf> {
    std::env::var_os("LOCALAPPDATA").map(|d| PathBuf::from(d).join("Companion").join("browser-pipe"))
}

fn open_pipe(path: &str) -> io::Result<File> {
    for _ in 0..10 {
        match OpenOptions::new().read(true).write(true).open(path) {
            Err(e) if e.raw_os_error() == Some(231) => thread::sleep(Duration::from_millis(100)), // all busy
            other => return other,
        }
    }
    Err(io::Error::new(io::ErrorKind::WouldBlock, "the core's pipe stayed busy"))
}

/// Two connections, one per direction: a pipe opened without overlapped I/O can't read and write
/// at the same time from two threads.
fn connect(origin: &str) -> io::Result<(File, File)> {
    let file = pipe_file().ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "no app-data folder"))?;
    let name = std::fs::read_to_string(file)?;
    let path = pipe_name(&name).ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "bad pipe name"))?;
    let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let pair = format!("{:x}{:x}", std::process::id(), nanos);
    let mut up = open_pipe(&path)?;
    let hello = format!(
        r#"{{"role":"up","pair":"{pair}","origin":"{}","pid":{}}}"#,
        json_escape(origin),
        std::process::id()
    );
    write_frame(&mut up, hello.as_bytes())?;
    let mut down = open_pipe(&path)?;
    write_frame(&mut down, format!(r#"{{"role":"down","pair":"{pair}"}}"#).as_bytes())?;
    Ok((up, down))
}

enum Msg {
    Frame(Vec<u8>),
    CoreGone,
}

type Out = Arc<Mutex<io::Stdout>>;

fn tell_browser(out: &Out, data: &[u8]) {
    if data.len() > MAX_TO_BROWSER {
        eprintln!("companion host: dropped a {} byte message (over Chrome's 1 MB limit)", data.len());
        return;
    }
    if let Ok(mut o) = out.lock() {
        if write_frame(&mut *o, data).is_err() {
            std::process::exit(0); // the browser has gone
        }
    }
}

fn core_status(out: &Out, up: bool) {
    tell_browser(out, format!(r#"{{"event":"core","up":{up}}}"#).as_bytes());
}

fn run(origin: String) {
    let out: Out = Arc::new(Mutex::new(io::stdout()));
    let (tx, rx): (Sender<Msg>, Receiver<Msg>) = mpsc::channel();

    // browser -> channel; the browser closing stdin means it's done with us
    let from_browser = tx.clone();
    thread::spawn(move || {
        let mut input = io::stdin().lock();
        loop {
            match read_frame(&mut input, MAX_FROM_BROWSER) {
                Ok(Some(frame)) => {
                    if from_browser.send(Msg::Frame(frame)).is_err() {
                        break;
                    }
                }
                _ => std::process::exit(0),
            }
        }
    });

    let mut said_down = false;
    loop {
        let (mut up, mut down) = match connect(&origin) {
            Ok(pipes) => pipes,
            Err(_) => {
                if !said_down {
                    core_status(&out, false);
                    said_down = true;
                }
                // drop what the browser sent while the core was away: nobody asked for it
                let deadline = std::time::Instant::now() + RETRY;
                while let Some(left) = deadline.checked_duration_since(std::time::Instant::now()) {
                    if rx.recv_timeout(left).is_err() {
                        break;
                    }
                }
                continue;
            }
        };
        core_status(&out, true);

        // core -> browser
        let to_browser = out.clone();
        let gone = tx.clone();
        thread::spawn(move || {
            while let Ok(Some(frame)) = read_frame(&mut down, MAX_FROM_CORE) {
                tell_browser(&to_browser, &frame);
            }
            let _ = gone.send(Msg::CoreGone);
        });

        // browser -> core, until the core goes away
        loop {
            match rx.recv() {
                Ok(Msg::Frame(frame)) => {
                    if write_frame(&mut up, &frame).is_err() {
                        break;
                    }
                }
                Ok(Msg::CoreGone) => break,
                Err(_) => return,
            }
        }
        drop(up);
        core_status(&out, false);
        said_down = true;
        thread::sleep(RETRY);
    }
}

fn main() {
    let origin = std::env::args().nth(1);
    if !origin_allowed(origin.as_deref()) {
        eprintln!("companion host: refused a caller that isn't Companion's extension");
        std::process::exit(2);
    }
    run(origin.unwrap_or_default());
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn frames_round_trip() {
        let mut buf = Vec::new();
        write_frame(&mut buf, br#"{"id":1}"#).unwrap();
        write_frame(&mut buf, b"").unwrap();
        assert_eq!(&buf[..4], &8u32.to_le_bytes());
        let mut r = Cursor::new(buf);
        assert_eq!(read_frame(&mut r, 100).unwrap().unwrap(), br#"{"id":1}"#);
        assert_eq!(read_frame(&mut r, 100).unwrap().unwrap(), b"");
        assert!(read_frame(&mut r, 100).unwrap().is_none(), "clean end");
    }

    #[test]
    fn oversized_and_cut_off_frames_are_errors() {
        let mut big = Vec::new();
        write_frame(&mut big, &[b'x'; 50]).unwrap();
        assert!(read_frame(&mut Cursor::new(big), 10).is_err());
        assert!(read_frame(&mut Cursor::new(vec![5u8, 0]), 10).is_err());
        let mut short = 9u32.to_le_bytes().to_vec();
        short.extend_from_slice(b"abc");
        assert!(read_frame(&mut Cursor::new(short), 100).is_err());
    }

    #[test]
    fn only_companions_extension_may_start_it() {
        assert!(origin_allowed(Some("chrome-extension://nobdbpbigehahabefiejfdnndfajmpcm/")));
        assert!(!origin_allowed(Some("chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/")));
        assert!(!origin_allowed(Some("https://example.com/")));
        assert!(!origin_allowed(None));
    }

    #[test]
    fn the_pipe_name_cannot_point_elsewhere() {
        assert_eq!(pipe_name("companion-browser-1a2b3c4d\r\n").as_deref(),
                   Some(r"\\.\pipe\companion-browser-1a2b3c4d"));
        assert!(pipe_name(r"..\..\evil").is_none());
        assert!(pipe_name(r"\\server\pipe\x").is_none());
        assert!(pipe_name("short").is_none());
        assert!(pipe_name("").is_none());
    }

    #[test]
    fn hello_text_is_escaped() {
        assert_eq!(json_escape("a\"b\\c\n"), "a\\\"b\\\\c\\u000a");
    }
}
