import json
import os
from pathlib import Path
import re
from shutil import copytree
import sys
from tempfile import NamedTemporaryFile
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import libtorrent as lt


def settings_path():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LibtorrentWindowsInterface" / "settings.json"


def load_destination(path):
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    folder = settings.get("destination") if isinstance(settings, dict) else None
    return folder if isinstance(folder, str) and folder.strip() else str(Path.home() / "Downloads")


def save_destination(path, folder):
    write_state(path, json.dumps({"destination": folder}, ensure_ascii=False).encode("utf-8"))


def write_state(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            temporary.replace(path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


def save_downloads(session, handles, path):
    for handle in handles:
        handle.save_resume_data(lt.torrent_handle.save_info_dict | lt.torrent_handle.flush_disk_cache)
    pending = set(handles)
    snapshots = {}
    deadline = time.monotonic() + 10
    while pending:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Истекло время ожидания данных о загрузках.")
        session.wait_for_alert(max(1, int(remaining * 1000)))
        for alert in session.pop_alerts():
            if isinstance(alert, lt.save_resume_data_alert):
                snapshots[alert.handle] = lt.write_resume_data_buf(alert.params)
                pending.discard(alert.handle)
            elif isinstance(alert, lt.save_resume_data_failed_alert):
                raise RuntimeError(alert.message())
    write_state(path, lt.bencode([snapshots[handle] for handle in handles]))


def download_subfolder(params):
    name = params.ti.name() if params.ti else params.name
    hashes = params.ti.info_hashes() if params.ti else params.info_hashes
    identifier = str(hashes.v1 if hashes.has_v1() else hashes.v2)
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:60].rstrip(" .")
    return f"{safe_name or 'Torrent'} [{identifier[:12]}]"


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
    session = lt.session({"alert_mask": lt.alert.category_t.status_notification})
    source = tk.StringVar()
    preferences = settings_path()
    resume_path = preferences.with_name("downloads.bencode")
    destination = tk.StringVar(value=load_destination(preferences))
    downloads = {}
    rechecking = set()

    def close_window():
        folder = destination.get().strip()
        try:
            if folder:
                save_destination(preferences, str(Path(folder).expanduser().resolve()))
            save_downloads(session, list(downloads.values()), resume_path)
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror("Сохранение загрузок", f"Не удалось сохранить состояние.\n{error}", parent=window)
            return
        window.destroy()

    window.protocol("WM_DELETE_WINDOW", close_window)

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
            path = Path(folder).expanduser().resolve() / download_subfolder(params)
            path.mkdir(parents=True, exist_ok=True)
            params.save_path = str(path)
            params.flags |= lt.torrent_flags.duplicate_is_error
            handle = session.add_torrent(params)
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror("Не удалось добавить торрент", str(error))
            return
        row = insert_download(handle, value)
        table.selection_set(row)
        table.see(row)
        source.set("")
        update_details()

    def insert_download(handle, fallback):
        status = handle.status()
        row = table.insert("", "end", values=(status.name or fallback, f"{status.progress:.0%}", ""))
        downloads[row] = handle
        return row

    def restore_downloads():
        try:
            snapshots = lt.bdecode(resume_path.read_bytes())
            if not isinstance(snapshots, list):
                raise ValueError("Неверный формат списка загрузок.")
            for snapshot in snapshots:
                params = lt.read_resume_data(snapshot)
                insert_download(session.add_torrent(params), params.name or download_subfolder(params))
        except FileNotFoundError:
            return
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            messagebox.showerror("Восстановление загрузок", str(error), parent=window)

    def update_tracker():
        handle = selected_handle()
        if handle is None:
            return
        handle.unset_flags(lt.torrent_flags.auto_managed)
        if handle.status().has_metadata:
            rechecking.add(handle)
            handle.force_recheck()
            handle.resume()
        else:
            handle.resume()
            handle.force_reannounce()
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
            for button in (pause_button, resume_button, files_button, tracker_button):
                button.state(["disabled"])
            return
        status = handle.status()
        paused = bool(status.flags & lt.torrent_flags.paused)
        pause_button.state(["disabled"] if paused else ["!disabled"])
        resume_button.state(["!disabled"] if paused else ["disabled"])
        files_button.state(["!disabled"] if status.has_metadata else ["disabled"])
        tracker_button.state(["disabled"] if handle in rechecking else ["!disabled"])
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
        for alert in session.pop_alerts():
            if isinstance(alert, lt.torrent_checked_alert) and alert.handle in rechecking:
                rechecking.remove(alert.handle)
                if not alert.handle.status().flags & lt.torrent_flags.paused:
                    alert.handle.force_reannounce()
        for row, handle in downloads.items():
            status = handle.status()
            if status.errc.value():
                detail = status.errc.message()
            elif status.flags & lt.torrent_flags.paused:
                detail = "На паузе"
            elif handle in rechecking:
                detail = "Проверка файлов"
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
    tracker_button = ttk.Button(panel, text="Обновить трекер", command=update_tracker)
    tracker_button.grid(row=8, columnspan=2, sticky="w", pady=(8, 0))
    restore_downloads()
    refresh()
    window.mainloop()


def format_size(size):
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ"):
        if size < 1024 or unit == "ТиБ":
            return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
        size /= 1024


if __name__ == "__main__":
    main()
