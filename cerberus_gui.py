"""Simple window for hiding a message or a file inside a video."""
import os
import subprocess
import tkinter as tk
from tkinter import filedialog, ttk

import cerberus_core as core
from common import StegoError, StegoWindow, VideoInfo, size_text

SAVE_TYPES = [("MKV video", "*.mkv"), ("MP4 video", "*.mp4")]


class App(StegoWindow):
    def __init__(self):
        super().__init__("Cerberus Stegano")
        self.build_hide(self.add_tab("  Hide  "))
        self.build_reveal(self.add_tab("  Reveal  "))

    def build_hide(self, tab):
        self.cover, self.output = tk.StringVar(), tk.StringVar()
        self.kind, self.secret, self.password = tk.StringVar(value="text"), tk.StringVar(), tk.StringVar()
        self.path_row(tab, 0, "Video", self.cover, lambda: self.pick_video(self.cover, self.cover_chosen))
        self.room = self.hint(tab, 1, text="Choose the video that will carry the hidden data. The original is not changed.")
        choice = ttk.Frame(tab)
        choice.grid(row=2, column=0, columnspan=3, sticky="w", pady=5)
        ttk.Label(choice, text="Hide a").pack(side="left")
        for value, label in (("text", "message"), ("file", "picture or file")):
            ttk.Radiobutton(choice, text=label, value=value, variable=self.kind,
                            command=self.kind_changed).pack(side="left", padx=(10, 0))
        self.holder = ttk.Frame(tab)
        self.holder.grid(row=3, column=0, columnspan=3, sticky="nsew")
        self.holder.columnconfigure(1, weight=1)
        tab.rowconfigure(3, weight=1)
        self.text_frame = ttk.Frame(self.holder)
        self.message = tk.Text(self.text_frame, height=7, width=60, wrap="word", font=("Segoe UI", 10), undo=True)
        self.message.pack(fill="both", expand=True)
        self.file_frame = ttk.Frame(self.holder)
        self.file_frame.columnconfigure(1, weight=1)
        self.path_row(self.file_frame, 0, "File to hide", self.secret, self.pick_secret)
        self.kind_changed()
        self.password_row(tab, 4, self.password, "optional; if set, it is needed to reveal the data")
        self.path_row(tab, 5, "Save new video as", self.output, lambda: self.pick_save(self.output, SAVE_TYPES))
        self.hint(tab, 6, text="The new video is lossless, so it will be much bigger than the original. Play it in VLC. "
                               "Send it as a file: converting it or uploading it to YouTube, WhatsApp etc. "
                               "destroys the hidden data.")
        self.hide_button = self.go_button(tab, 7, "Hide it", self.do_hide)

    def build_reveal(self, tab):
        self.carrier, self.folder, self.password2 = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.path_row(tab, 0, "Video", self.carrier, lambda: self.pick_video(self.carrier, self.carrier_chosen))
        self.password_row(tab, 1, self.password2, "only if one was used")
        self.path_row(tab, 2, "Save files in", self.folder, self.pick_folder)
        self.hint(tab, 3, text="A hidden message appears below. A hidden file is saved in the folder above.")
        self.found = tk.Text(tab, height=8, width=60, wrap="word", font=("Segoe UI", 10), state="disabled")
        self.found.grid(row=4, column=0, columnspan=3, sticky="nsew")
        tab.rowconfigure(4, weight=1)
        extra = ttk.Frame(tab)
        extra.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.copy = ttk.Button(extra, text="Copy message", state="disabled", command=self.copy_message)
        self.copy.pack(side="left")
        self.show = ttk.Button(extra, text="Show file in folder", state="disabled", command=self.show_file)
        self.show.pack(side="left", padx=8)
        self.reveal_button = self.go_button(tab, 6, "Reveal hidden data", self.do_reveal)

    # ---- choices
    def cover_chosen(self, path):
        try:
            info = VideoInfo(path)
        except StegoError as error:
            self.say_error(str(error))
            return
        room = core.capacity(info)
        self.room["text"] = (f"{info.width} × {info.height}, {info.duration:.0f} seconds. "
                             + (f"Room for about {size_text(room)} of hidden data." if room else
                                "Its length is unknown, so the room is checked while hiding."))
        self.output.set(os.path.splitext(path)[0] + "_hidden.mkv")

    def carrier_chosen(self, path):
        self.folder.set(os.path.dirname(path))

    def pick_secret(self):
        path = filedialog.askopenfilename(parent=self, title="Choose the file to hide")
        if path:
            self.secret.set(os.path.normpath(path))

    def pick_folder(self):
        path = filedialog.askdirectory(parent=self, title="Choose a folder", initialdir=self.folder.get() or None)
        if path:
            self.folder.set(os.path.normpath(path))

    def kind_changed(self):
        text = self.kind.get() == "text"
        (self.file_frame if text else self.text_frame).pack_forget()
        (self.text_frame if text else self.file_frame).pack(fill="both", expand=True)

    # ---- jobs
    def do_hide(self):
        video, output, password = self.cover.get().strip(), self.output.get().strip(), self.password.get()
        message, secret, text = self.message.get("1.0", "end-1c"), self.secret.get().strip(), self.kind.get() == "text"
        if not video or not output:
            return self.say_error("Choose a video and where to save the new one.")
        if text and not message:
            return self.say_error("Type the message you want to hide.")
        if not text and not os.path.isfile(secret):
            return self.say_error("Choose the file you want to hide.")

        def work(progress, cancel):
            if text:
                data, name = message.encode("utf-8"), ""
            else:
                info = VideoInfo(video)  # check the size before loading a huge file
                if info.frames and os.path.getsize(secret) > core.capacity(info):
                    raise StegoError(f"That file is too big for this video. It can hold about "
                                     f"{size_text(core.capacity(info))}; the file is {size_text(os.path.getsize(secret))}.")
                with open(secret, "rb") as handle:
                    data, name = handle.read(), os.path.basename(secret)
            return core.hide(video, output, b"T" if text else b"F", name, data, password, progress, cancel)

        self.start("Hiding…", work, lambda path: self.status.set(
            f"Done, and checked that it reads back. Saved {path} ({size_text(os.path.getsize(path))})."))

    def do_reveal(self):
        video, folder, password = self.carrier.get().strip(), self.folder.get().strip(), self.password2.get()
        if not video:
            return self.say_error("Choose the video to look in.")
        if not os.path.isdir(folder):
            return self.say_error("Choose a folder for any file that is found.")
        self.set_found("")
        self.copy["state"] = self.show["state"] = "disabled"

        def work(progress, cancel):
            kind, name, data = core.extract(video, password, progress, cancel)
            return (data.decode("utf-8"), None) if kind == b"T" else (None, core.save_file(folder, name, data))

        self.start("Looking for hidden data…", work, self.revealed)

    def revealed(self, result):
        message, self.saved = result
        if message is not None:
            self.set_found(message)
            self.copy["state"] = "normal"
            self.status.set("Hidden message found.")
        else:
            self.set_found("Hidden file saved as:\n" + self.saved)
            self.show["state"] = "normal"
            self.status.set("Hidden file found and saved. Only open it if you trust where the video came from.")

    def set_found(self, text):
        self.found["state"] = "normal"
        self.found.delete("1.0", "end")
        self.found.insert("1.0", text)
        self.found["state"] = "disabled"

    def copy_message(self):
        self.clipboard_clear()
        self.clipboard_append(self.found.get("1.0", "end-1c"))

    def show_file(self):
        subprocess.Popen(f'explorer /select,"{self.saved}"')


if __name__ == "__main__":
    App().mainloop()
