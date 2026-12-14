"""Web-form support for the fake platform: reads, fills and the submit button, all in memory."""

from __future__ import annotations


def _copy_form(form):
    import copy
    return copy.deepcopy(form)


class FormPlatformMixin:
    browser = None                  # a FakeBrowser, once a test opens one
    fill_ok = True

    def form_read(self, w, with_options=True):
        self.calls.append(("form_read", w.hwnd))
        b = self.browser
        if b is None or w.hwnd != b.window.hwnd:
            return None
        form = _copy_form(b.form)
        for f in form.fields:
            if f.kind == "password":
                f.value = ""                 # never read
            if not with_options and f.kind == "select":
                f.options = []
        return form

    def form_fill(self, w, ref, text):
        self.calls.append(("form_fill", ref, text))
        if not self.fill_ok:
            return False
        self.browser.field(ref).value = text
        return True

    def form_choose(self, w, ref, option):
        self.calls.append(("form_choose", ref, option))
        f = self.browser.field(ref)
        if option not in f.options:
            return False
        f.value = option
        return True

    def form_tick(self, w, ref, on):
        self.calls.append(("form_tick", ref, on))
        self.browser.field(ref).checked = on
        return True

    def form_press(self, w, ref):
        self.calls.append(("form_press", ref))
        b = self.browser
        b.pressed.append(ref)
        if b.on_submit == "next":
            from companion.forms.model import Form
            b.form = Form("Welcome to the society", "https://society.example.org/thanks", [], [])
        elif b.on_submit == "invalid":
            b.field("f2").invalid = True
        elif b.on_submit == "captcha":
            b.form.captcha = True
        return True

    def window_jpeg(self, w):
        return b"\xff\xd8jpeg"
