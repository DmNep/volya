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
_E5, _G5, _A5, _B5, _E6 = 659.25, 783.99, 880.0, 987.77, 1318.51

# (частота, мс) - "дзинь-длин": E5 -> A5 -> E6, с мягким хвостом
_NOTES = ((_E5, 90), (_A5, 100), (_E6, 260))
_data = None
_lock = threading.Lock()


def _tone(freq, ms, vol=0.35):
    n = int(SR * ms / 1000)
    out = bytearray()
    for i in range(n):
        t = i / SR
        s = math.sin(2 * math.pi * freq * t) * 0.6 + math.sin(2 * math.pi * freq * 2 * t) * 0.25
        s *= math.exp(-3.5 * i / n) * vol * 32767
        out += struct.pack("<h", max(-32768, min(32767, int(s))))
    return out


def _wav():
    global _data
    with _lock:
        if _data is None:
            body = b"".join(_tone(f, ms) for f, ms in _NOTES)
            buf = BytesIO()
            w = wave.open(buf, "w")
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(body)
            w.close()
            _data = buf.getvalue()
        return _data


def play():
    """Играть сигнал в фоне. Тихо делает ничего, если звука нет или не Windows."""
    if sys.platform != "win32":
        return
    try:
        import winsound
        data = _wav()

        def _run():
            try:
                winsound.PlaySound(data, winsound.SND_MEMORY)
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True).start()
    except Exception:
        pass
