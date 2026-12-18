"""Звуковая сигнатура Воли: короткие синтезированные "дзинь-длин"-ноты, без внешних файлов.

Мелодия синтезируется один раз при первом вызове (sin-волна с экспоненциальным
затуханием, два гармоника), играется через winsound в отдельном потоке, чтобы
не блокировать вывод. На не-Windows и при ошибках звука - тихий no-op.
"""
import math
import struct
import sys
import threading
import wave
from io import BytesIO

SR = 44100
_E5, _A5 = 659.25, 880.0
_A4, _E4 = 440.0, 329.63
_VOL = 0.22

# успех: "дзинь-длин" E5 -> A5 (восходящие); ошибка: "бз-з" A4 -> E4 (нисходящие)
_NOTES = ((_E5, 130), (_A5, 220))
_ERR_NOTES = ((_A4, 150), (0, 50), (_E4, 300))
_cache = {}
_lock = threading.Lock()


def _tone(freq, ms, vol=_VOL):
    n = int(SR * ms / 1000)
    out = bytearray()
    for i in range(n):
        t = i / SR
        s = math.sin(2 * math.pi * freq * t) * 0.6 + math.sin(2 * math.pi * freq * 2 * t) * 0.25
        s *= math.exp(-3.5 * i / n) * vol * 32767
        out += struct.pack("<h", max(-32768, min(32767, int(s))))
    return out


def _wav(notes_key="ok"):
    global _data
    notes = _NOTES if notes_key == "ok" else _ERR_NOTES
    with _lock:
        if notes_key not in _cache:
            body = b"".join(b"\x00\x00" * int(SR * gap / 1000) if f == 0 else _tone(f, ms)
                            for f, ms in notes)
            buf = BytesIO()
            w = wave.open(buf, "w")
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(body)
            w.close()
            _cache[notes_key] = buf.getvalue()
        return _cache[notes_key]


def _play(notes_key):
    """Играть заданные ноты в фоне. Не-Windows: короткий символ BEL (звук терминала), ошибки глотаем."""
    if sys.platform != "win32":
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:
            pass
        return
    try:
        import winsound
        data = _wav(notes_key)

        def _run():
            try:
                winsound.PlaySound(data, winsound.SND_MEMORY)
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True).start()
    except Exception:
        pass


def play():
    """Успех: восходящий "дзинь-длин"."""
    _play("ok")


def error():
    """Ошибка: нисходящий "бз-з"."""
    _play("error")
