"""Win+Shift+S -> меню: объяснить / перевести (Gemini), проверить (claude.ai)."""
import base64, ctypes, hashlib, io, json, pathlib, threading, urllib.error, urllib.request, webbrowser
import tkinter as tk
from tkinter import messagebox, scrolledtext, simpledialog
from PIL import Image, ImageGrab

MODEL = "gemini-3.8-flash"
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
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return answer_text(json.load(r))
    except urllib.error.HTTPError as e:
        hint = "Лимит Gemini кончился, попробуйте позже.\n" if e.code == 429 else ""
        return f"{hint}Ошибка {e.code}: {e.read().decode(errors='replace')[:500]}"
    except Exception as e:
        return f"Не получилось: {e}"


def ask_openrouter(key, prompt, png):
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    body = {"model": "openrouter/free", "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]}]}
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions", json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)["choices"][0]["message"]["content"] or "Пустой ответ"
    except urllib.error.HTTPError as e:
        return f"Ошибка OpenRouter {e.code}: {e.read().decode(errors='replace')[:500]}"
    except Exception as e:
        return f"Не получилось: {e!r}"


def load_key(path, name):
    key = path.read_text().strip() if path.exists() else ""
    if not key:
        key = (simpledialog.askstring("Ключ", f"Вставьте ключ {name}:", show="*") or "").strip()
        if key:
            path.write_text(key)
    return key


def window(root, title):
    w = tk.Toplevel(root)
    w.title(title)
    w.attributes("-topmost", True)
    w.attributes("-alpha", 0.92)
    w.focus_force()
    return w


def show_answer(root, ask, key, prompt, png):
    w = window(root, "Ответ")
    box = scrolledtext.ScrolledText(w, width=70, height=22, wrap="word", font=("Segoe UI", 11))
    box.pack(fill="both", expand=True)
    box.insert("end", "Думаю...")
    result = []
    threading.Thread(target=lambda: result.append(ask(key, prompt, png)), daemon=True).start()

    def poll():
        if not box.winfo_exists():
            return
        if result:
            box.delete("1.0", "end")
            box.insert("end", result[0])
        else:
            w.after(200, poll)
    poll()


def show_menu(root, key, router_key, png):
    m = window(root, "Скриншот")
    m.geometry(f"+{root.winfo_pointerx()}+{root.winfo_pointery()}")

    def gemini(prompt):
        m.destroy()
        show_answer(root, ask_gemini, key, prompt, png)

    def backup():
        m.destroy()
        show_answer(root, ask_openrouter, router_key, CHECK, png)

    def claude():
        webbrowser.open("https://claude.ai/new")  # скриншот остаётся в буфере: Ctrl+V
        fallback.pack(fill="x", padx=8, pady=4)

    for label, action in (("Объяснить", lambda: gemini(EXPLAIN)),
                          ("Перевести", lambda: gemini(TRANSLATE)),
                          ("Проверить (Claude): потом Ctrl+V", claude)):
        tk.Button(m, text=label, width=34, command=action).pack(fill="x", padx=8, pady=4)
    fallback = tk.Button(m, text="Лимит кончился → OpenRouter", command=backup)


def main():
    root = tk.Tk()
    root.withdraw()
    key = load_key(KEY_FILE, "Gemini API")
    if not key:
        return
    router_key = load_key(ROUTER_KEY_FILE, "OpenRouter")
    clip_number = ctypes.windll.user32.GetClipboardSequenceNumber
    seen, last = clip_number(), None

    def watch():
        nonlocal seen, last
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
                        show_menu(root, key, router_key, buf.getvalue())
            except OSError:
                pass  # буфер занят, повторим на следующем круге
        root.after(400, watch)

    messagebox.showinfo("Готово", "Программа работает. Нажимайте Win+Shift+S.\nЗакрыть: Диспетчер задач.")
    watch()
    root.mainloop()


if __name__ == "__main__":
    main()
