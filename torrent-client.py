from pathlib import Path
import os
from shutil import copytree
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import libtorrent as lt


def open_window():
    try:
        return tk.Tk()
    except tk.TclError:
        # Use local copies when Tcl cannot load scripts from the Python installation.
        for variable, directory in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
            target = Path(sys.prefix) / "tcl" / directory
            copytree(Path(sys.base_prefix) / "tcl" / directory, target, dirs_exist_ok=True)
            os.environ[variable] = str(target)
        return tk.Tk()


def main():
    window = open_window()
    window.title("Торрент-клиент")
    window.geometry("820x650")
    session = lt.session()
    source = tk.StringVar()
    destination = tk.StringVar(value=str(Path.home() / "Downloads"))
    downloads = {}

    def selected_handle():
        selection = table.selection()
        return downloads[selection[0]] if selection else None

    def select_files(info, priorities):
        dialog = tk.Toplevel(window)
        dialog.title("Файлы торрента")
        dialog.geometry("680x420")
        dialog.transient(window)
        dialog.grab_set()
        ttk.Label(dialog, text="Отметьте файлы для загрузки (Ctrl или Shift для выбора нескольких)").pack(pady=8)
        frame = ttk.Frame(dialog)
        frame.pack(fill="both", expand=True, padx=10)
        files = tk.Listbox(frame, selectmode="extended", exportselection=False)
        scrollbar = ttk.Scrollbar(frame, command=files.yview)
        files.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        files.pack(fill="both", expand=True)
        storage = info.files()
        indices = []
        for index in range(storage.num_files()):
            if storage.file_flags(index) & storage.flag_pad_file:
                continue
            indices.append(index)
            files.insert("end", f"{storage.file_path(index)}  ({format_size(storage.file_size(index))})")
            if priorities[index]:
                files.selection_set(len(indices) - 1)

        result = None

        def confirm():
            selected = files.curselection()
            if not selected:
                messagebox.showerror("Файлы торрента", "Выберите хотя бы один файл.", parent=dialog)
                return
            nonlocal result
            result = [0] * storage.num_files()
            for row in selected:
                result[indices[row]] = 4
            dialog.destroy()

        buttons = ttk.Frame(dialog, padding=8)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Выбрать все", command=lambda: files.selection_set(0, "end")).pack(side="left")
        ttk.Button(buttons, text="Снять выбор", command=lambda: files.selection_clear(0, "end")).pack(side="left")
        ttk.Button(buttons, text="Отмена", command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Применить", command=confirm).pack(side="right")
        window.wait_window(dialog)
        return result

    def choose_torrent():
        path = filedialog.askopenfilename(filetypes=[("Торрент-файлы", "*.torrent")])
        if path:
            source.set(path)

    def choose_destination():
        path = filedialog.askdirectory()
        if path:
            destination.set(path)

    def add_download():
        value = source.get().strip()
        folder = destination.get().strip()
        if not value or not folder:
            messagebox.showerror("Загрузка", "Укажите торрент или magnet-ссылку и папку загрузки.")
            return
        try:
            if value.lower().startswith("magnet:"):
                params = lt.parse_magnet_uri(value)
            else:
                params = lt.add_torrent_params()
                params.ti = lt.torrent_info(value)
                priorities = select_files(params.ti, [4] * params.ti.num_files())
                if priorities is None:
                    return
                params.file_priorities = priorities
            path = Path(folder).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            params.save_path = str(path)
            params.flags |= lt.torrent_flags.duplicate_is_error
            handle = session.add_torrent(params)
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror("Не удалось добавить торрент", str(error))
            return
        row = table.insert("", "end", values=(handle.status().name or value, "0%", ""))
        downloads[row] = handle
        table.selection_set(row)
        table.see(row)
        source.set("")
        update_details()

    def change_pause(pause):
        handle = selected_handle()
        if handle is None:
            return
        if pause:
            handle.unset_flags(lt.torrent_flags.auto_managed)
            handle.pause()
        else:
            handle.resume()
        update_details()

    def change_files():
        handle = selected_handle()
        if handle is None or not handle.status().has_metadata:
            return
        priorities = select_files(handle.torrent_file(), handle.get_file_priorities())
        if priorities is not None:
            handle.prioritize_files(priorities)
            update_details()

    def update_details(event=None):
        handle = selected_handle()
        if handle is None:
            details.set("Выберите торрент, чтобы увидеть подробности.")
            for button in (pause_button, resume_button, files_button):
                button.state(["disabled"])
            return
        status = handle.status()
        paused = bool(status.flags & lt.torrent_flags.paused)
        pause_button.state(["disabled"] if paused else ["!disabled"])
        resume_button.state(["!disabled"] if paused else ["disabled"])
        files_button.state(["!disabled"] if status.has_metadata else ["disabled"])
        files_summary = "Ожидание метаданных"
        if status.has_metadata:
            priorities = handle.get_file_priorities()
            storage = handle.torrent_file().files()
            wanted = [
                priority for index, priority in enumerate(priorities)
                if not storage.file_flags(index) & storage.flag_pad_file
            ]
            files_summary = f"{sum(bool(priority) for priority in wanted)} из {len(wanted)}"
        details.set(
            f"{status.name or 'Торрент'}\n"
            f"Папка: {status.save_path}\n"
            f"Файлы для загрузки: {files_summary}\n"
            f"Загружено: {format_size(status.total_wanted_done)} из {format_size(status.total_wanted)}"
            f"    Отдано за сеанс: {format_size(status.total_payload_upload)}\n"
            f"Скачивание: {format_size(status.download_payload_rate)}/с"
            f"    Отдача: {format_size(status.upload_payload_rate)}/с\n"
            f"Подключённые пиры: {status.num_peers}    Из них сиды: {status.num_seeds}"
        )

    def refresh():
        for row, handle in downloads.items():
            status = handle.status()
            if status.errc.value():
                detail = status.errc.message()
            elif status.flags & lt.torrent_flags.paused:
                detail = "На паузе"
            elif status.is_seeding:
                detail = "Раздаётся"
            elif status.is_finished:
                detail = "Выбранные файлы загружены"
            elif not status.has_metadata:
                detail = "Ожидание метаданных"
            else:
                detail = f"{status.download_payload_rate / 1024:.0f} КиБ/с"
            name = status.name or table.set(row, "name")
            table.item(row, values=(name, f"{status.progress:.0%}", detail))
        update_details()
        window.after(1000, refresh)

    panel = ttk.Frame(window, padding=12)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(5, weight=1)
    ttk.Label(panel, text="Файл .torrent или magnet-ссылка").grid(row=0, sticky="w")
    ttk.Entry(panel, textvariable=source).grid(row=1, column=0, sticky="ew", padx=(0, 8))
    ttk.Button(panel, text="Выбрать файл", command=choose_torrent).grid(row=1, column=1, sticky="ew")
    ttk.Label(panel, text="Папка загрузки").grid(row=2, sticky="w", pady=(8, 0))
    ttk.Entry(panel, textvariable=destination).grid(row=3, column=0, sticky="ew", padx=(0, 8))
    ttk.Button(panel, text="Выбрать папку", command=choose_destination).grid(row=3, column=1, sticky="ew")
    ttk.Button(panel, text="Начать загрузку", command=add_download).grid(row=4, sticky="w", pady=10)

    table = ttk.Treeview(panel, columns=("name", "progress", "status"), show="headings")
    table.heading("name", text="Торрент")
    table.heading("progress", text="Прогресс")
    table.heading("status", text="Состояние")
    table.column("name", width=300)
    table.column("progress", width=85, stretch=False)
    table.column("status", width=180)
    table.grid(row=5, column=0, columnspan=2, sticky="nsew")
    table.configure(selectmode="browse")
    table.bind("<<TreeviewSelect>>", update_details)
    actions = ttk.Frame(panel)
    actions.grid(row=6, columnspan=2, sticky="w", pady=8)
    pause_button = ttk.Button(actions, text="Пауза", command=lambda: change_pause(True))
    resume_button = ttk.Button(actions, text="Продолжить", command=lambda: change_pause(False))
    files_button = ttk.Button(actions, text="Выбрать файлы", command=change_files)
    for button in (pause_button, resume_button, files_button):
        button.pack(side="left", padx=(0, 8))
    details = tk.StringVar()
    info_panel = ttk.LabelFrame(panel, text="Подробности", padding=8)
    info_panel.grid(row=7, columnspan=2, sticky="ew")
    ttk.Label(info_panel, textvariable=details, wraplength=730).pack(anchor="w")
    refresh()
    window.mainloop()


def format_size(size):
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ"):
        if size < 1024 or unit == "ТиБ":
            return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
        size /= 1024


if __name__ == "__main__":
    main()
