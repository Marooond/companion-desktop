// The orb renderer lives at orb/orb-engine.js (SPEC Part H: used as-is). Copy it into the page
// folder at build time so there's one source of truth; the copy is git-ignored.
use std::path::Path;

fn main() {
    let src = Path::new("../../orb/orb-engine.js");
    let dst = Path::new("../ui/vendor/orb-engine.js");
    println!("cargo:rerun-if-changed={}", src.display());
    std::fs::create_dir_all(dst.parent().unwrap()).expect("create ui/vendor");
    std::fs::copy(src, dst).expect("copy orb-engine.js (is the orb/ folder present?)");
    tauri_build::build()
}
