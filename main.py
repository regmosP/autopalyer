import threading
import time
import tkinter as tk
from collections import defaultdict
from pathlib import Path
from tkinter import filedialog, messagebox

import mido
from pynput.keyboard import Controller


WHITE_NOTE_TO_KEY = {
    # Lower octave
    48: "z",  # C3
    50: "x",  # D3
    52: "c",  # E3
    53: "v",  # F3
    55: "b",  # G3
    57: "n",  # A3
    59: "m",  # B3
    # Middle octave (C do -> A)
    60: "a",  # C4
    62: "s",  # D4
    64: "d",  # E4
    65: "f",  # F4
    67: "g",  # G4
    69: "h",  # A4
    71: "j",  # B4
    # Higher octave
    72: "q",  # C5
    74: "w",  # D5
    76: "e",  # E5
    77: "r",  # F5
    79: "t",  # G5
    81: "y",  # A5
    83: "u",  # B5
}


class MidiPlaybackEngine:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._state_lock = threading.Lock()
        self._is_playing = False
        self._current_file: Path | None = None
        self._keyboard = Controller()
        self._pressed_notes: dict[int, int] = defaultdict(int)

    @property
    def is_playing(self) -> bool:
        with self._state_lock:
            return self._is_playing

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    @property
    def current_file(self) -> Path | None:
        with self._state_lock:
            return self._current_file

    def play(
        self,
        file_path: Path,
        on_finished,
        on_error,
    ) -> None:
        self.stop(wait=True)

        self._stop_event.clear()
        self._pause_event.clear()

        with self._state_lock:
            self._is_playing = True
            self._current_file = file_path

        def _worker() -> None:
            completed = False
            try:
                midi = mido.MidiFile(str(file_path))

                for msg in midi:
                    if self._stop_event.is_set():
                        break

                    delay = msg.time
                    elapsed = 0.0
                    while elapsed < delay:
                        if self._stop_event.is_set():
                            break
                        if self._pause_event.is_set():
                            time.sleep(0.05)
                            continue
                        step = min(0.01, delay - elapsed)
                        time.sleep(step)
                        elapsed += step

                    if self._stop_event.is_set():
                        break

                    while self._pause_event.is_set() and not self._stop_event.is_set():
                        time.sleep(0.05)

                    if self._stop_event.is_set():
                        break

                    self._handle_message(msg)

                completed = not self._stop_event.is_set()
            except Exception as exc:
                on_error(exc)
            finally:
                self._release_all_pressed_keys()

                with self._state_lock:
                    self._is_playing = False
                    self._current_file = None

                on_finished(completed)

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()

    def pause(self) -> None:
        if self.is_playing:
            self._pause_event.set()

    def resume(self) -> None:
        self._pause_event.clear()

    def toggle_pause(self) -> bool:
        if not self.is_playing:
            return False

        if self._pause_event.is_set():
            self._pause_event.clear()
            return False

        self._pause_event.set()
        return True

    def stop(self, wait: bool = False) -> None:
        self._stop_event.set()
        self._pause_event.clear()
        if wait and self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _handle_message(self, msg: mido.Message) -> None:
        if msg.is_meta or msg.type not in {"note_on", "note_off"}:
            return

        note = msg.note
        key = WHITE_NOTE_TO_KEY.get(note)
        if key is None:
            # Black keys and out-of-range notes are intentionally ignored.
            return

        if msg.type == "note_on" and msg.velocity > 0:
            if self._pressed_notes[note] == 0:
                self._keyboard.press(key)
            self._pressed_notes[note] += 1
            return

        if self._pressed_notes[note] > 0:
            self._pressed_notes[note] -= 1
            if self._pressed_notes[note] == 0:
                self._keyboard.release(key)

    def _release_all_pressed_keys(self) -> None:
        for note, count in list(self._pressed_notes.items()):
            if count <= 0:
                continue
            key = WHITE_NOTE_TO_KEY.get(note)
            if key is not None:
                self._keyboard.release(key)
        self._pressed_notes.clear()


class MidiAutoPlayerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("MIDI Auto Player")
        self.root.geometry("780x480")
        self.root.minsize(700, 420)

        self.engine = MidiPlaybackEngine()
        self.playlist: list[Path] = []
        self.current_index: int | None = None

        self._build_ui()

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.columnconfigure(1, weight=2)
        self.root.rowconfigure(0, weight=1)

        controls = tk.Frame(self.root, padx=14, pady=14)
        controls.grid(row=0, column=0, sticky="nsew")

        playlist_panel = tk.Frame(self.root, padx=14, pady=14)
        playlist_panel.grid(row=0, column=1, sticky="nsew")

        tk.Label(controls, text="Transport", font=("Segoe UI", 11, "bold")).pack(anchor="w")

        tk.Button(controls, text="Import MIDI", width=18, command=self.import_midi).pack(pady=(10, 6), anchor="w")
        tk.Button(controls, text="Play", width=18, command=self.play_selected).pack(pady=6, anchor="w")
        self.pause_btn = tk.Button(controls, text="Pause", width=18, command=self.toggle_pause)
        self.pause_btn.pack(pady=6, anchor="w")
        tk.Button(controls, text="Stop", width=18, command=self.stop).pack(pady=6, anchor="w")

        tk.Label(controls, text="Playlist", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(20, 0))

        self.loop_var = tk.BooleanVar(value=False)
        tk.Checkbutton(controls, text="Auto play next", variable=self.loop_var).pack(anchor="w", pady=(8, 8))

        tk.Button(controls, text="Remove Selected", width=18, command=self.remove_selected).pack(pady=4, anchor="w")
        tk.Button(controls, text="Clear Playlist", width=18, command=self.clear_playlist).pack(pady=4, anchor="w")

        self.status_var = tk.StringVar(value="Ready")
        tk.Label(controls, textvariable=self.status_var, fg="#1f4d8f", wraplength=220, justify="left").pack(
            anchor="w", pady=(16, 0)
        )

        tk.Label(playlist_panel, text="Files", font=("Segoe UI", 11, "bold")).pack(anchor="w")

        list_frame = tk.Frame(playlist_panel)
        list_frame.pack(fill="both", expand=True, pady=(8, 0))

        self.listbox = tk.Listbox(list_frame, selectmode="browse", activestyle="dotbox")
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<Double-Button-1>", lambda _evt: self.play_selected())

        scrollbar = tk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        scrollbar.pack(side="right", fill="y")
        self.listbox.configure(yscrollcommand=scrollbar.set)

    def import_midi(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Choose MIDI files",
            filetypes=[("MIDI files", "*.mid *.midi"), ("All files", "*.*")],
        )

        if not paths:
            return

        for raw in paths:
            path = Path(raw)
            if path not in self.playlist:
                self.playlist.append(path)
                self.listbox.insert(tk.END, path.name)

        self.status_var.set(f"Imported {len(paths)} file(s).")

    def play_selected(self) -> None:
        if not self.playlist:
            messagebox.showinfo("Playlist empty", "Please import at least one MIDI file.")
            return

        selection = self.listbox.curselection()
        if not selection:
            if self.current_index is not None:
                index = self.current_index
            else:
                index = 0
                self.listbox.select_set(index)
        else:
            index = selection[0]

        self.current_index = index
        self._start_playback(index)

    def _start_playback(self, index: int) -> None:
        path = self.playlist[index]
        self._highlight_current(index)

        def on_finished(completed: bool) -> None:
            self.root.after(0, lambda: self._on_song_finished(completed))

        def on_error(exc: Exception) -> None:
            self.root.after(0, lambda: self._on_play_error(exc))

        self.engine.play(path, on_finished=on_finished, on_error=on_error)
        self.pause_btn.configure(text="Pause")
        self.status_var.set(f"Playing: {path.name}")

    def _on_song_finished(self, completed: bool) -> None:
        if not completed:
            self.status_var.set("Stopped")
            return

        if self.loop_var.get() and self.current_index is not None and self.playlist:
            next_index = (self.current_index + 1) % len(self.playlist)
            self.current_index = next_index
            self._start_playback(next_index)
            return

        self.status_var.set("Finished")

    def _on_play_error(self, exc: Exception) -> None:
        self.status_var.set("Playback error")
        messagebox.showerror(
            "Playback error",
            "Unable to play MIDI.\n\n"
            "Make sure target application window is active and key input is allowed.\n\n"
            f"Details: {exc}",
        )

    def toggle_pause(self) -> None:
        if not self.engine.is_playing:
            return

        paused = self.engine.toggle_pause()
        if paused:
            self.pause_btn.configure(text="Resume")
            self.status_var.set("Paused")
        else:
            self.pause_btn.configure(text="Pause")
            current = self.engine.current_file
            if current is not None:
                self.status_var.set(f"Playing: {current.name}")

    def stop(self) -> None:
        self.engine.stop(wait=False)
        self.pause_btn.configure(text="Pause")
        self.status_var.set("Stopped")

    def remove_selected(self) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return

        index = selection[0]
        self.listbox.delete(index)
        del self.playlist[index]

        if self.current_index is None:
            return

        if index == self.current_index:
            self.engine.stop(wait=False)
            self.current_index = None
            self.status_var.set("Removed current song")
        elif index < self.current_index:
            self.current_index -= 1

    def clear_playlist(self) -> None:
        self.engine.stop(wait=False)
        self.playlist.clear()
        self.listbox.delete(0, tk.END)
        self.current_index = None
        self.status_var.set("Playlist cleared")

    def _highlight_current(self, index: int) -> None:
        self.listbox.selection_clear(0, tk.END)
        self.listbox.select_set(index)
        self.listbox.activate(index)
        self.listbox.see(index)


def main() -> None:
    root = tk.Tk()
    app = MidiAutoPlayerApp(root)

    def _on_close() -> None:
        app.engine.stop(wait=True)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
