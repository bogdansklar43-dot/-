"""Win+Shift+S -> меню: объяснить / перевести (Gemini), проверить (claude.ai)."""
import base64, ctypes, hashlib, io, json, os, pathlib, queue, subprocess, sys, threading, time, urllib.error, urllib.request, webbrowser
import tkinter as tk
from tkinter import messagebox, scrolledtext
from PIL import Image, ImageDraw, ImageGrab, ImageTk

MODEL = "gemini-3.8-flash"
# Запасные модели OpenRouter по очереди (нужны модели, которые видят картинки; DeepSeek сам по себе картинки не читает).
# Список можно менять: названия моделей смотрите на openrouter.ai/models (фильтр: Free + Image).
ROUTER_MODELS = ["openrouter/free", "google/gemma-3-27b-it:free", "meta-llama/llama-3.2-11b-vision-instruct:free"]
KEY_FILE = pathlib.Path.home() / ".screen_helper_key"  # вне папки проекта, не попадёт на GitHub
ROUTER_KEY_FILE = pathlib.Path.home() / ".screen_helper_openrouter_key"
EXPLAIN = "Объясни по-русски простыми словами, что на скриншоте."
TRANSLATE = "Переведи весь текст со скриншота на русский. Если он уже на русском, переведи на английский."
CHECK = "Проверь код или текст на скриншоте: найди ошибки и покажи исправленный вариант. Отвечай по-русски."


def answer_text(data):
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError):
        parts = []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return text or "Пустой ответ: " + json.dumps(data, ensure_ascii=False)[:500]


def ask_gemini(key, prompt, png):
    body = {"contents": [{"parts": [
        {"text": prompt},
        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode()}}]}]}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": key})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return True, answer_text(json.load(r))
        except urllib.error.HTTPError as e:
            if e.code == 503 and attempt < 2:  # модель перегружена, пробуем ещё раз
                time.sleep(3)
                continue
            hint = "Лимит Gemini кончился, попробуйте позже.\n" if e.code == 429 else ""
            hint = hint or ("Gemini сейчас перегружен, попробуйте через минуту.\n" if e.code == 503 else "")
            return False, f"{hint}Ошибка {e.code}: {e.read().decode(errors='replace')[:500]}"
        except Exception as e:
            return False, f"Не получилось: {e}"


def ask_openrouter(key, prompt, png):
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    errors = []
    for model in ROUTER_MODELS:
        body = {"model": model, "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]}]}
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions", json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                text = json.load(r)["choices"][0]["message"]["content"]
            if text:
                return True, f"[OpenRouter: {model}]\n\n{text}"
            errors.append(f"{model}: пустой ответ")
        except urllib.error.HTTPError as e:
            errors.append(f"{model}: ошибка {e.code} {e.read().decode(errors='replace')[:150]}")
        except Exception as e:
            errors.append(f"{model}: {e!r}")
    return False, "OpenRouter тоже не ответил:\n" + "\n".join(errors)


def ask_auto(keys, prompt, png):
    """Сначала Gemini; если отказал (перегрузка, лимит, ошибка) - сразу запасные модели через OpenRouter."""
    gemini_error = "Ключ Gemini не задан."
    if keys["gemini"]:
        ok, text = ask_gemini(keys["gemini"], prompt, png)
        if ok:
            return text
        gemini_error = text
    if not keys["router"]:
        return gemini_error + "\n\nСовет: вставьте ключ OpenRouter (⚙ Ключи API), и при отказе Gemini ответ придёт оттуда сам."
    ok, text = ask_openrouter(keys["router"], prompt, png)
    if ok:
        return "Gemini не ответил, использован запасной вариант.\n" + text
    return gemini_error + "\n\n" + text


TRAY = []  # значок возле часов (если получилось его создать)


def make_icon(size=256):
    """Иконка приложения: синий квадрат с рамкой-прицелом скриншота."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=(37, 99, 235, 255))
    a, b, n, w = size * 0.22, size * 0.78, size * 0.2, max(2, size // 14)
    for pts in (((a, a + n), (a, a), (a + n, a)), ((b - n, a), (b, a), (b, a + n)),
                ((a, b - n), (a, b), (a + n, b)), ((b - n, b), (b, b), (b, b - n))):
        d.line(pts, fill="white", width=w, joint="curve")
    c, r = size / 2, size * 0.07
    d.ellipse((c - r, c - r, c + r, c + r), fill="white")
    return img


def already_running():
    ctypes.windll.kernel32.CreateMutexW(None, False, "ScreenHelper_single_instance")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


def startup_link():
    return pathlib.Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/ScreenHelper.lnk"


def make_shortcut(kind):
    """kind: 'Desktop' или 'Startup'. Возвращает путь к созданному ярлыку."""
    exe = sys.executable
    frozen = getattr(sys, "frozen", False)
    args = "" if frozen else f'"{pathlib.Path(__file__).resolve()}"'
    q = lambda t: str(t).replace("'", "''")
    ps = (f"$d=[Environment]::GetFolderPath('{kind}');$p=Join-Path $d 'ScreenHelper.lnk';"
          f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
          f"$s.TargetPath='{q(exe)}';$s.Arguments='{q(args)}';$s.WorkingDirectory='{q(pathlib.Path(exe).parent)}';"
          f"$s.IconLocation='{q(exe)},0';$s.Save();Write-Output $p")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                         creationflags=0x08000000, check=True)  # без чёрного окна
    return out.stdout.strip()


def start_tray(commands):
    try:
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem("Открыть окно", lambda icon, item: commands.put("show"), default=True),
            pystray.MenuItem("Ключи API", lambda icon, item: commands.put("keys")),
            pystray.MenuItem("Выход", lambda icon, item: commands.put("quit")))
        icon = pystray.Icon("ScreenHelper", make_icon(64), "ScreenHelper: Win+Shift+S", menu)
        icon.run_detached()
        TRAY.append(icon)
        return True
    except Exception:
        return False


def quit_app(root):
    for icon in TRAY:
        try:
            icon.stop()
        except Exception:
            pass
    root.destroy()


def read_key(path):
    return path.read_text().strip() if path.exists() else ""


def settings(root, keys):
    """Окно, где можно вставить или заменить ключи (Ctrl+V работает)."""
    w = window(root, "Ключи API")
    fields = []
    for row, (name, label, path) in enumerate((("gemini", "Gemini API", KEY_FILE),
                                               ("router", "OpenRouter", ROUTER_KEY_FILE))):
        tk.Label(w, text=label + ":").grid(row=row, column=0, sticky="w", padx=8, pady=6)
        e = tk.Entry(w, width=50, show="*")
        e.insert(0, keys[name])
        e.grid(row=row, column=1, padx=8, pady=6)
        fields.append((name, path, e))

    def toggle():
        for _, _, e in fields:
            e.config(show="" if shown.get() else "*")

    def save():
        for name, path, e in fields:
            keys[name] = e.get().strip()
            if keys[name]:
                path.write_text(keys[name])
            elif path.exists():
                path.unlink()
        w.destroy()

    shown = tk.BooleanVar()
    tk.Checkbutton(w, text="Показать ключи", variable=shown, command=toggle).grid(
        row=2, column=1, sticky="w", padx=8)
    tk.Button(w, text="Сохранить", width=16, command=save).grid(row=3, column=1, sticky="e", padx=8, pady=8)
    fields[0][2].focus_set()


def window(root, title):
    w = tk.Toplevel(root)
    w.title(title)
    w.attributes("-topmost", True)
    w.attributes("-alpha", 0.92)
    w.focus_force()
    return w


def show_answer(root, keys, prompt, png):
    w = window(root, "Ответ")
    box = scrolledtext.ScrolledText(w, width=70, height=22, wrap="word", font=("Segoe UI", 11))
    box.pack(fill="both", expand=True)
    box.insert("end", "Думаю...")
    result = []
    threading.Thread(target=lambda: result.append(ask_auto(keys, prompt, png)), daemon=True).start()

    def poll():
        if not box.winfo_exists():
            return
        if result:
            box.delete("1.0", "end")
            box.insert("end", result[0])
        else:
            w.after(200, poll)
    poll()


def show_menu(root, keys, png):
    m = window(root, "Скриншот")
    m.geometry(f"+{root.winfo_pointerx()}+{root.winfo_pointery()}")

    def gemini(prompt):
        m.destroy()
        if not keys["gemini"] and not keys["router"]:
            settings(root, keys)  # ни одного ключа ещё нет
            return
        show_answer(root, keys, prompt, png)

    def setup():
        m.destroy()
        settings(root, keys)

    def claude():
        webbrowser.open("https://claude.ai/new")  # скриншот остаётся в буфере: Ctrl+V

    for label, action in (("Объяснить", lambda: gemini(EXPLAIN)),
                          ("Перевести", lambda: gemini(TRANSLATE)),
                          ("Проверить (Claude): потом Ctrl+V", claude)):
        tk.Button(m, text=label, width=34, command=action).pack(fill="x", padx=8, pady=4)
    tk.Button(m, text="⚙ Ключи API", width=34, command=setup).pack(fill="x", padx=8, pady=4)
    tk.Button(m, text="Закрыть программу совсем", width=34, command=lambda: quit_app(root)).pack(fill="x", padx=8, pady=4)


def main():
    if already_running():
        ctypes.windll.user32.MessageBoxW(0, "ScreenHelper уже работает: ищите значок возле часов.", "ScreenHelper", 0x40)
        return
    root = tk.Tk()
    root.withdraw()  # корень всегда скрыт, как раньше; окно программы - отдельное
    try:
        root.iconphoto(True, ImageTk.PhotoImage(make_icon(64)))
    except Exception:
        pass
    keys = {"gemini": read_key(KEY_FILE), "router": read_key(ROUTER_KEY_FILE)}
    commands = queue.Queue()
    tray = start_tray(commands)

    panel = tk.Toplevel(root)
    panel.title("ScreenHelper")
    hide = panel.withdraw if tray else panel.iconify  # без значка у часов окно только сворачиваем
    panel.protocol("WM_DELETE_WINDOW", hide)
    tk.Label(panel, text="Программа работает.\nНажимайте Win+Shift+S.", font=("Segoe UI", 11),
             padx=20, pady=10).pack()
    tk.Button(panel, text="⚙ Ключи API (Gemini / OpenRouter)", width=36,
              command=lambda: settings(root, keys)).pack(padx=10, pady=3)

    def desktop_link():
        try:
            messagebox.showinfo("Ярлык", "Ярлык создан:\n" + make_shortcut("Desktop"), parent=panel)
        except Exception as e:
            messagebox.showerror("Ярлык", f"Не получилось: {e}", parent=panel)

    def toggle_autostart():
        try:
            if autostart.get():
                make_shortcut("Startup")
            elif startup_link().exists():
                startup_link().unlink()
        except Exception as e:
            messagebox.showerror("Автозапуск", f"Не получилось: {e}", parent=panel)

    tk.Button(panel, text="Создать ярлык на рабочем столе", width=36, command=desktop_link).pack(padx=10, pady=3)
    autostart = tk.BooleanVar(value=startup_link().exists())
    tk.Checkbutton(panel, text="Запускать вместе с Windows", variable=autostart,
                   command=toggle_autostart).pack(padx=10, pady=3)
    tk.Button(panel, text="Свернуть (работает в фоне)", width=36, command=hide).pack(padx=10, pady=3)
    tk.Button(panel, text="Выход", width=36, command=lambda: quit_app(root)).pack(padx=10, pady=(3, 10))
    if not keys["gemini"] and not keys["router"]:
        settings(root, keys)

    clip_number = ctypes.windll.user32.GetClipboardSequenceNumber
    seen, last = clip_number(), None

    def watch():
        nonlocal seen, last
        while not commands.empty():  # команды из значка у часов
            cmd = commands.get_nowait()
            if cmd == "show":
                panel.deiconify()
                panel.lift()
                panel.focus_force()
            elif cmd == "keys":
                settings(root, keys)
            elif cmd == "quit":
                quit_app(root)
                return
        number = clip_number()
        if number != seen:
            try:
                img = ImageGrab.grabclipboard()
                seen = number
                if isinstance(img, Image.Image):
                    buf = io.BytesIO()
                    img.save(buf, "PNG")
                    digest = hashlib.sha256(buf.getvalue()).digest()
                    if digest != last:  # Windows может записать один снимок дважды
                        last = digest
                        show_menu(root, keys, buf.getvalue())
            except OSError:
                pass  # буфер занят, повторим на следующем круге
        root.after(400, watch)

    watch()
    root.mainloop()
    os._exit(0)  # гарантированно гасим и значок у часов


if __name__ == "__main__":
    main()
