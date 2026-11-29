import ctypes
import math
import queue
import sys
import time
from datetime import datetime, timedelta

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QMimeData,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QDrag,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QLineEdit, QMenu, QWidget


RING_TRACK = QColor(255, 255, 255, 45)
RING_ACTIVE = QColor(255, 255, 255, 235)
RING_CHARGING = QColor(52, 211, 153)
RING_LOW = QColor(248, 81, 73)
WHITE = QColor(255, 255, 255)
# 剪贴板相关元素统一的蓝色强调色
CLIP_BLUE = QColor(74, 158, 255)
# 番茄钟图标主题色
POMODORO_TINT = QColor(255, 84, 84)


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def _faded(color: QColor, alpha: float) -> QColor:
    """按 alpha 缩放颜色自身的不透明度。"""
    result = QColor(color)
    result.setAlphaF(color.alphaF() * _clamp01(alpha))
    return result


def _spring_ease(time_s: float, zeta: float = 0.72, omega: float = 20.0) -> float:
    """与主灵动岛一致的阻尼弹簧阶跃响应，保证新增元素动画质感统一。"""
    if time_s <= 0.0:
        return 0.0
    omega_d = omega * math.sqrt(1.0 - zeta * zeta)
    decay = math.exp(-zeta * omega * time_s)
    return 1.0 - decay * (
        math.cos(omega_d * time_s) + (zeta * omega / omega_d) * math.sin(omega_d * time_s)
    )


def _draw_scissors(
    painter: QPainter, center_x: float, center_y: float, size: float, color: QColor
) -> None:
    """绘制纯色剪刀图标，避免 emoji 彩色字形。"""
    painter.save()
    pen = QPen(color, 1.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    radius = size * 0.15
    handle_dx = -size * 0.24
    handle_dy = size * 0.24
    painter.drawEllipse(QPointF(center_x + handle_dx, center_y + handle_dy), radius, radius)
    painter.drawEllipse(QPointF(center_x + handle_dx, center_y - handle_dy), radius, radius)

    painter.drawLine(
        QPointF(center_x + handle_dx, center_y + handle_dy),
        QPointF(center_x - size * 0.02, center_y + size * 0.02),
    )
    painter.drawLine(
        QPointF(center_x + handle_dx, center_y - handle_dy),
        QPointF(center_x - size * 0.02, center_y - size * 0.02),
    )
    painter.drawLine(
        QPointF(center_x - size * 0.08, center_y),
        QPointF(center_x + size * 0.48, center_y + size * 0.28),
    )
    painter.drawLine(
        QPointF(center_x - size * 0.08, center_y),
        QPointF(center_x + size * 0.48, center_y - size * 0.28),
    )
    painter.restore()


def _draw_copy_glyph(
    painter: QPainter, center_x: float, center_y: float, size: float, color: QColor
) -> None:
    """两个叠放的圆角矩形，表示复制。"""
    pen = QPen(color, 1.2)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.save()
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    back = QRectF(
        center_x - size * 0.46,
        center_y - size * 0.5,
        size * 0.62,
        size * 0.78,
    )
    front = QRectF(
        center_x - size * 0.16,
        center_y - size * 0.28,
        size * 0.62,
        size * 0.78,
    )
    painter.drawRoundedRect(back, 2.0, 2.0)
    painter.setBrush(QColor(0, 0, 0, 240))
    painter.drawRoundedRect(front, 2.0, 2.0)
    painter.restore()


def _draw_bolt(
    painter: QPainter, center_x: float, center_y: float, height: float, color: QColor
) -> None:
    """绘制单色闪电，避免 emoji 彩色字形。"""
    width = height * 0.55
    shape = (
        (0.60, 0.00),
        (0.10, 0.58),
        (0.44, 0.58),
        (0.34, 1.00),
        (0.90, 0.40),
        (0.54, 0.40),
    )
    left = center_x - width / 2
    top = center_y - height / 2
    path = QPainterPath()
    for index, (px, py) in enumerate(shape):
        point = QPointF(left + px * width, top + py * height)
        if index == 0:
            path.moveTo(point)
        else:
            path.lineTo(point)
    path.closeSubpath()

    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPath(path)
    painter.restore()


def _draw_tomato(
    painter: QPainter, center_x: float, center_y: float, size: float, color: QColor
) -> None:
    """纯色番茄图标：圆润果实 + 三尖叶萼，小尺寸下轮廓依然清晰。"""
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)

    # 果实：略扁的圆
    painter.drawEllipse(
        QPointF(center_x, center_y + size * 0.14), size * 0.40, size * 0.34
    )

    # 叶萼：贴着果实顶部的三尖锯齿叶冠，比果身窄一圈
    calyx = QPainterPath()
    calyx.moveTo(center_x - size * 0.32, center_y - size * 0.14)
    calyx.lineTo(center_x - size * 0.19, center_y - size * 0.28)
    calyx.lineTo(center_x - size * 0.08, center_y - size * 0.20)
    calyx.lineTo(center_x, center_y - size * 0.34)
    calyx.lineTo(center_x + size * 0.08, center_y - size * 0.20)
    calyx.lineTo(center_x + size * 0.19, center_y - size * 0.28)
    calyx.lineTo(center_x + size * 0.32, center_y - size * 0.14)
    calyx.lineTo(center_x + size * 0.10, center_y - size * 0.08)
    calyx.lineTo(center_x - size * 0.10, center_y - size * 0.08)
    calyx.closeSubpath()
    painter.drawPath(calyx)
    painter.restore()


def _paint_battery_ring(
    painter: QPainter,
    center_x: float,
    center_y: float,
    diameter: float,
    thickness: float,
    percent: float,
    charging: bool,
    show_text: bool,
    alpha: float,
) -> None:
    """0% 从顶部起顺时针增长的电量圆环。"""
    if alpha <= 0.01:
        return

    value = max(0, min(100, int(round(percent))))
    low = value < 20 and not charging
    inset = thickness / 2 + 1
    arc_rect = QRectF(
        center_x - diameter / 2 + inset,
        center_y - diameter / 2 + inset,
        diameter - inset * 2,
        diameter - inset * 2,
    )

    pen = QPen(_faded(RING_TRACK, alpha), thickness)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawArc(arc_rect, 0, 360 * 16)

    if value > 0:
        active = RING_CHARGING if charging else (RING_LOW if low else RING_ACTIVE)
        pen.setColor(_faded(active, alpha))
        painter.setPen(pen)
        painter.drawArc(arc_rect, 90 * 16, -int(360 * 16 * value / 100))

    if not show_text:
        if charging:
            _draw_bolt(painter, center_x, center_y, 9, _faded(WHITE, alpha))
        return

    if charging:
        _draw_bolt(painter, center_x, center_y - 10, 11, _faded(WHITE, alpha))

    font = painter.font()
    font.setFamily("Segoe UI")
    font.setPixelSize(12)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(_faded(RING_LOW if low else WHITE, alpha))

    text_center_y = center_y + (8 if charging else 0)
    text_rect = QRectF(
        center_x - diameter / 2,
        text_center_y - diameter / 4,
        diameter,
        diameter / 2,
    )
    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, f"{value}%")


class BatteryWorker(QThread):
    """后台线程读取电池信息，避免阻塞 UI。"""

    updated = pyqtSignal(object)
    INTERVAL_MS = 3000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = True

    def run(self) -> None:
        try:
            import psutil
        except ImportError:
            return

        while self._running:
            try:
                battery = psutil.sensors_battery()
            except Exception:
                battery = None

            if battery is None:
                self.updated.emit(None)
            else:
                self.updated.emit(
                    {
                        "percent": float(battery.percent),
                        "charging": bool(battery.power_plugged),
                        "secs_left": int(battery.secsleft),
                    }
                )

            slept = 0
            while self._running and slept < self.INTERVAL_MS:
                self.msleep(100)
                slept += 100

    def stop(self) -> None:
        self._running = False
        self.wait(1500)


class AltDoubleTapWatcher(QThread):
    """全局监听 Alt 键：0.4 秒内连按两次时发出信号，用于提前结束番茄钟。"""

    alt_double_tapped = pyqtSignal()

    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    WM_KEYUP = 0x0101
    WM_SYSKEYDOWN = 0x0104
    WM_SYSKEYUP = 0x0105
    WM_QUIT = 0x0012
    VK_LMENU = 0xA4
    VK_RMENU = 0xA5
    DOUBLE_TAP_SECONDS = 0.40

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = True
        self._thread_id = 0
        self._hook = None
        self._proc = None
        self._alt_down = False
        self._last_tap = 0.0

    def run(self) -> None:
        from ctypes import wintypes

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        hook_proc = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t
        )
        # 显式声明原型，避免 64 位下 lParam 被截断成 32 位而溢出
        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            hook_proc,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.UnhookWindowsHookEx.restype = ctypes.c_int
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        user32.GetMessageW.restype = ctypes.c_int

        def _callback(code: int, wparam: int, lparam: int) -> int:
            if code == 0 and self._running:
                try:
                    info = ctypes.cast(
                        lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)
                    ).contents
                    if info.vkCode in (self.VK_LMENU, self.VK_RMENU):
                        if wparam in (self.WM_KEYDOWN, self.WM_SYSKEYDOWN):
                            # 按住 Alt 时系统会持续重复 KEYDOWN，只认第一次
                            if not self._alt_down:
                                self._alt_down = True
                                now = time.monotonic()
                                if now - self._last_tap <= self.DOUBLE_TAP_SECONDS:
                                    self._last_tap = 0.0
                                    self.alt_double_tapped.emit()
                                else:
                                    self._last_tap = now
                        elif wparam in (self.WM_KEYUP, self.WM_SYSKEYUP):
                            self._alt_down = False
                except Exception:
                    pass
            return user32.CallNextHookEx(self._hook, code, wparam, lparam)

        # 回调必须被持有，否则可能被垃圾回收导致钩子失效
        self._proc = hook_proc(_callback)
        self._hook = user32.SetWindowsHookExW(self.WH_KEYBOARD_LL, self._proc, None, 0)
        if not self._hook:
            return
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None

    def stop(self) -> None:
        self._running = False
        try:
            if self._thread_id:
                ctypes.windll.user32.PostThreadMessageW(
                    self._thread_id, self.WM_QUIT, 0, 0
                )
        except Exception:
            pass
        if not self.wait(800):
            # 消息循环未退出（极端情况）：直接卸载钩子再等一次
            try:
                if self._hook:
                    ctypes.windll.user32.UnhookWindowsHookEx(self._hook)
                    self._hook = None
            except Exception:
                pass
            self.wait(200)


def _timespan_ms(value: object) -> int:
    """把 WinRT TimeSpan 转成毫秒（pywinrt 通常投影为 timedelta）。"""
    if value is None:
        return 0
    total_seconds = getattr(value, "total_seconds", None)
    if callable(total_seconds):
        return int(total_seconds() * 1000)
    return int(getattr(value, "duration", 0) / 10_000)


def _format_ms(value: float) -> str:
    """把毫秒格式化为 m:ss，用于进度条两端的时间文字。"""
    total_seconds = max(0, int(value // 1000))
    return f"{total_seconds // 60}:{total_seconds % 60:02d}"


# 音柱兜底配色：预设蓝色渐变（封面占位、主色低饱和或取色异常时使用）
WAVE_FALLBACK_STOPS = (
    (0.0, QColor(120, 196, 255)),
    (1.0, QColor(48, 104, 240)),
)


def _kmeans_dominant_color(image: QImage, clusters: int = 4) -> QColor | None:
    """降采样封面后做 K-Means 聚类，返回像素占比最高的簇颜色；失败返回 None。"""
    if image is None or image.isNull():
        return None
    sample = image.convertToFormat(QImage.Format.Format_RGB32).scaled(
        56,
        56,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    samples: list[tuple[float, float, float]] = []
    for y in range(sample.height()):
        for x in range(sample.width()):
            color = sample.pixelColor(x, y)
            if color.alpha() < 128:
                continue
            red = float(color.red())
            green = float(color.green())
            blue = float(color.blue())
            # 跳过近乎纯黑/纯白的像素，避免边框或大面积背景把主色拉灰
            if max(red, green, blue) < 20.0 or min(red, green, blue) > 240.0:
                continue
            samples.append((red, green, blue))
    if not samples:
        return None

    # 按亮度排序后均匀取 k 个初始中心，结果稳定且不依赖随机数
    samples.sort(key=lambda item: item[0] * 0.299 + item[1] * 0.587 + item[2] * 0.114)
    count = len(samples)
    step = count / float(clusters)
    centers = [
        samples[min(count - 1, int(step * (index + 0.5)))] for index in range(clusters)
    ]
    weights = [0] * clusters
    for _ in range(12):
        sums = [[0.0, 0.0, 0.0] for _ in range(clusters)]
        weights = [0] * clusters
        for red, green, blue in samples:
            best = 0
            best_dist = float("inf")
            for index, (center_r, center_g, center_b) in enumerate(centers):
                dist = (
                    (red - center_r) ** 2
                    + (green - center_g) ** 2
                    + (blue - center_b) ** 2
                )
                if dist < best_dist:
                    best_dist = dist
                    best = index
            weights[best] += 1
            sums[best][0] += red
            sums[best][1] += green
            sums[best][2] += blue
        for index in range(clusters):
            if weights[index]:
                total = float(weights[index])
                centers[index] = (
                    sums[index][0] / total,
                    sums[index][1] / total,
                    sums[index][2] / total,
                )

    dominant = max(range(clusters), key=lambda index: weights[index])
    red, green, blue = centers[dominant]
    return QColor(int(red), int(green), int(blue))


def _wave_stops_from_cover_color(color: QColor | None) -> tuple:
    """把封面主色转成 HSL 同色系的亮色/暗色垂直渐变；低饱和或异常时回退橙红。"""
    if color is None or not color.isValid():
        return WAVE_FALLBACK_STOPS
    hue = color.hslHueF()
    saturation = color.hslSaturationF()
    lightness = color.lightnessF()
    if hue < 0.0 or saturation < 0.35:
        return WAVE_FALLBACK_STOPS
    base_light = _clamp(lightness, 0.44, 0.62)
    light = QColor.fromHslF(
        hue, min(1.0, saturation * 0.95), min(0.86, base_light + 0.20)
    )
    base = QColor.fromHslF(hue, min(1.0, saturation * 1.05), base_light)
    dark = QColor.fromHslF(
        hue, min(1.0, saturation * 1.15), max(0.20, base_light - 0.18)
    )
    return ((0.0, light), (0.55, base), (1.0, dark))


class PaletteWorker(QThread):
    """后台线程：K-Means 提取封面主色并生成音柱渐变，避免阻塞 UI。"""

    ready = pyqtSignal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = True
        self._requests: "queue.Queue" = queue.Queue()

    def request(self, key: str, image: QImage) -> None:
        self._requests.put((key, image))

    def run(self) -> None:
        while self._running:
            try:
                key, image = self._requests.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                stops = _wave_stops_from_cover_color(_kmeans_dominant_color(image))
            except Exception:
                stops = WAVE_FALLBACK_STOPS
            if self._running:
                self.ready.emit(key, stops)

    def stop(self) -> None:
        self._running = False
        self.wait(1500)


class MediaWorker(QThread):
    """后台线程读取并控制 SMTC 媒体会话，避免阻塞 UI。"""

    updated = pyqtSignal(object)
    INTERVAL_MS = 1000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = True
        self._commands: "queue.Queue" = queue.Queue()
        self._manager = None
        self._manager_class = None
        # 专辑封面缓存：按曲目缓存，未取到时每个轮询周期重试
        self._thumb_key = None
        self._thumb_cache = None

    def request_toggle_play(self) -> None:
        self._commands.put(("toggle", 0))

    def request_skip_next(self) -> None:
        self._commands.put(("next", 0))

    def request_skip_previous(self) -> None:
        self._commands.put(("prev", 0))

    def request_seek(self, position_ms: int) -> None:
        self._commands.put(("seek", int(position_ms)))

    def run(self) -> None:
        try:
            import asyncio

            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            )
        except ImportError:
            return

        self._manager_class = MediaManager
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            while self._running:
                payload = None
                try:
                    payload = loop.run_until_complete(self._read_once())
                except Exception:
                    payload = None
                self.updated.emit(payload)

                slept = 0
                while self._running and slept < self.INTERVAL_MS:
                    self.msleep(100)
                    slept += 100
                    self._drain_commands(loop)
        finally:
            loop.close()

    async def _get_manager(self):
        if self._manager is None:
            self._manager = await self._manager_class.request_async()
        return self._manager

    async def _read_once(self) -> object:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
        )

        manager = await self._get_manager()
        session = manager.get_current_session()
        if session is None:
            return None

        info = await session.try_get_media_properties_async()
        status = session.get_playback_info().playback_status

        position_ms = 0
        duration_ms = 0
        try:
            timeline = session.get_timeline_properties()
            start_ms = _timespan_ms(timeline.start_time)
            position_ms = max(0, _timespan_ms(timeline.position) - start_ms)
            duration_ms = max(0, _timespan_ms(timeline.end_time) - start_ms)
        except Exception:
            pass

        # 原生 thumbnail 流：在后台线程异步读取并解码，UI 线程零阻塞
        cover = await self._read_thumbnail_cached(info)

        return {
            "title": info.title or "",
            "artist": info.artist or "",
            "playing": status == PlaybackStatus.PLAYING,
            "position_ms": position_ms,
            "duration_ms": duration_ms,
            "cover": cover,
        }

    async def _read_thumbnail_cached(self, info: object):
        """按曲目缓存封面；切歌时重新读取，尚未拿到时保持重试。"""
        key = ((info.title or ""), (info.artist or ""))
        if key != self._thumb_key:
            self._thumb_key = key
            self._thumb_cache = None
        if self._thumb_cache is None:
            self._thumb_cache = await self._read_thumbnail(info)
        return self._thumb_cache

    @staticmethod
    async def _read_thumbnail(info: object):
        """读取 SMTC 上报的 thumbnail 流并解码为 QImage；失败返回 None。"""
        try:
            reference = getattr(info, "thumbnail", None)
            if reference is None:
                return None
            stream = await reference.open_read_async()
            try:
                size = int(stream.size)
                if size <= 0 or size > 8 * 1024 * 1024:
                    return None
                from winsdk.windows.storage.streams import DataReader

                reader = DataReader(stream)
                await reader.load_async(size)
                buffer = reader.read_buffer(size)
                try:
                    data = bytes(buffer)
                except Exception:
                    data = memoryview(buffer).tobytes()
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
        except Exception:
            return None
        image = QImage.fromData(data)
        return None if image.isNull() else image

    def _drain_commands(self, loop) -> None:
        while not self._commands.empty():
            command = self._commands.get()
            try:
                loop.run_until_complete(self._apply(command))
            except Exception:
                pass

    async def _apply(self, command) -> None:
        from datetime import timedelta

        manager = await self._get_manager()
        session = manager.get_current_session()
        if session is None:
            return

        kind, value = command
        if kind == "toggle":
            await session.try_toggle_play_pause_async()
        elif kind == "next":
            await session.try_skip_next_async()
        elif kind == "prev":
            await session.try_skip_previous_async()
        elif kind == "seek":
            await session.try_change_playback_position_async(
                timedelta(milliseconds=value)
            )

    def stop(self) -> None:
        self._running = False
        self.wait(1500)


class ClipCapsule(QWidget):
    """主收起胶囊左侧的附属剪贴胶囊：蓝色剪刀 + 内容前三个字 + …，可缩为小圆。"""

    CLIP_WIDTH = 84
    CLIP_HEIGHT = 28
    CLIP_GAP = 6
    CIRCLE_WIDTH = 28

    entered = pyqtSignal()
    left = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.progress = 0.0
        self.preview = ""
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.resize(self.CLIP_WIDTH, self.CLIP_HEIGHT)
        self.setVisible(False)

    def set_preview(self, preview: str) -> None:
        if preview == self.preview:
            return
        self.preview = preview
        self.update()

    def set_progress(self, value: float) -> None:
        value = _clamp01(value)
        if abs(value - self.progress) < 0.002:
            return
        self.progress = value
        if value <= 0.005:
            if self.isVisible():
                self.setVisible(False)
        elif not self.isVisible():
            self.setVisible(True)
            self.raise_()
        self.update()

    def set_frame(self, x: int, y: int, width: int, height: int) -> None:
        width = max(self.CIRCLE_WIDTH, int(width))
        geometry = QRect(x, y, width, int(height))
        if geometry != self.geometry():
            self.setGeometry(geometry)

    def enterEvent(self, event) -> None:
        self.entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.left.emit()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        p = _clamp01(self.progress)
        if p <= 0.005:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(p)

        # 从右边缘向左展开；缩小为小圆时右边缘保持贴合主胶囊
        compact = _clamp01(
            (self.CLIP_WIDTH - self.width()) / (self.CLIP_WIDTH - self.CIRCLE_WIDTH)
        )
        scale = 0.70 + 0.30 * p
        painter.save()
        painter.translate(float(self.width()), self.height() / 2.0)
        painter.scale(scale, scale)
        painter.translate(-float(self.width()), -self.height() / 2.0)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        radius = rect.height() / 2.0
        painter.setBrush(QColor(0, 0, 0))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.drawRoundedRect(rect, radius, radius)

        icon_center = 17.0 + (self.width() / 2.0 - 17.0) * compact
        _draw_scissors(
            painter, icon_center, self.height() / 2.0, 13.0, _faded(CLIP_BLUE, 0.96)
        )

        text_alpha = _clamp01(1.0 - compact * 1.6)
        text_width = self.width() - 35.0
        if text_alpha > 0.02 and text_width > 12.0 and self.preview:
            font = painter.font()
            font.setFamily("Segoe UI")
            font.setPixelSize(11)
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(_faded(WHITE, 0.92 * text_alpha))
            text_rect = QRectF(27.0, 0.0, text_width, float(self.height()))
            shown = painter.fontMetrics().elidedText(
                self.preview, Qt.TextElideMode.ElideRight, int(text_rect.width())
            )
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                shown,
            )
        painter.restore()


class PomodoroCapsule(QWidget):
    """主岛左侧的番茄钟胶囊：番茄图标 + 剩余 mm:ss，双击切换卡片。"""

    WIDTH = 84
    HEIGHT = 28
    GAP = 6

    double_clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.progress = 0.0
        self.remaining = "25:00"
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.resize(self.WIDTH, self.HEIGHT)
        self.setVisible(False)

    def set_remaining(self, text: str) -> None:
        if text == self.remaining:
            return
        self.remaining = text
        self.update()

    def set_progress(self, value: float) -> None:
        value = _clamp01(value)
        if abs(value - self.progress) < 0.002:
            return
        self.progress = value
        if value <= 0.005:
            if self.isVisible():
                self.setVisible(False)
        elif not self.isVisible():
            self.setVisible(True)
            self.raise_()
        self.update()

    def set_frame(self, x: int, y: int, width: int, height: int) -> None:
        geometry = QRect(x, y, int(width), int(height))
        if geometry != self.geometry():
            self.setGeometry(geometry)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:
        p = _clamp01(self.progress)
        if p <= 0.005:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(p)

        # 与剪贴胶囊一致的弹出缩放：从 0.70 弹性放大到 1.0
        scale = 0.70 + 0.30 * p
        painter.save()
        painter.translate(float(self.width()), self.height() / 2.0)
        painter.scale(scale, scale)
        painter.translate(-float(self.width()), -self.height() / 2.0)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        radius = rect.height() / 2.0
        painter.setBrush(QColor(0, 0, 0))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.drawRoundedRect(rect, radius, radius)

        _draw_tomato(
            painter, 17.0, self.height() / 2.0, 13.0, _faded(POMODORO_TINT, 0.96)
        )

        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(_faded(WHITE, 0.94))
        painter.drawText(
            QRectF(28.0, 0.0, self.width() - 34.0, float(self.height())),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.remaining,
        )
        painter.restore()


def _wrap_two_lines(text: str, metrics: QFontMetrics, width: float) -> list[str]:
    """把剪贴文本折成最多两行，放不下时在第二行末尾加省略号。"""
    compact = " ".join(text.split())
    if not compact or width <= 8.0:
        return []
    visible = compact[:240]
    char_widths = [metrics.horizontalAdvance(char) for char in visible]
    lines: list[str] = []
    current = ""
    current_width = 0.0
    for char, char_width in zip(visible, char_widths):
        if current_width + char_width <= width:
            current += char
            current_width += char_width
            continue
        if current:
            lines.append(current)
        current = char
        current_width = char_width
        if len(lines) >= 2:
            break
    else:
        if current:
            lines.append(current)
        return lines[:2]

    if not lines:
        return []
    last = lines[-1]
    while last and metrics.horizontalAdvance(last + "…") > width:
        last = last[:-1]
    lines[-1] = last + "…"
    return lines[:2]


class ClipHistoryCard(QWidget):
    """剪贴历史卡片：纵向最多 5 行，支持逐条复制与拖拽。"""

    CARD_WIDTH = 300
    ROW_HEIGHT = 52
    ROW_SPACING = 4
    PADDING = 8
    THUMB_WIDTH = 56
    THUMB_HEIGHT = 28
    MAX_RECORDS = 5

    hover_entered = pyqtSignal()
    hover_left = pyqtSignal()
    interacted = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.progress = 0.0
        self.records: list[dict] = []
        self._hover_row = None
        self._hover_copy = False
        self._press_index = None
        self._press_pos = None
        self._copy_pressed = None
        self._dragging = False
        self._copy_handler = None
        self._anim_from = 0.0
        self._anim_target = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.resize(self.CARD_WIDTH, self._height_for(1))
        self.setVisible(False)

        self.card_animation = QVariantAnimation(self)
        self.card_animation.setStartValue(0.0)
        self.card_animation.setEndValue(1.0)
        self.card_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.card_animation.valueChanged.connect(self._on_card_tick)
        self.card_animation.finished.connect(self._on_card_finished)

    # ---- 数据 ----
    def set_copy_handler(self, handler) -> None:
        self._copy_handler = handler

    def is_dragging(self) -> bool:
        return self._dragging

    def set_records(self, records: list[dict]) -> None:
        self.records = list(records)[: self.MAX_RECORDS]
        self.resize(self.CARD_WIDTH, self._height_for(len(self.records)))
        self._hover_row = None
        self._hover_copy = False
        self.update()

    def _height_for(self, count: int) -> int:
        count = max(0, min(self.MAX_RECORDS, count))
        if count <= 0:
            return self.PADDING * 2 + self.ROW_HEIGHT
        return (
            self.PADDING * 2
            + count * self.ROW_HEIGHT
            + (count - 1) * self.ROW_SPACING
        )

    # ---- 显示/收起 ----
    def open_at(self, x: int, y: int) -> None:
        self.resize(self.CARD_WIDTH, self._height_for(len(self.records)))
        self.move(x, y)
        if not self.isVisible():
            self.progress = 0.0
            self.setVisible(True)
        self.raise_()
        self._animate(1.0)

    def close_animated(self) -> None:
        if not self.isVisible() or self._anim_target <= 0.0:
            return
        self._animate(0.0)

    def _animate(self, target: float) -> None:
        if (
            abs(self._anim_target - target) < 0.001
            and self.card_animation.state() == QVariantAnimation.State.Running
        ):
            return
        self.card_animation.stop()
        self._anim_from = self.progress
        self._anim_target = target
        self.card_animation.setDuration(300 if target > 0.5 else 220)
        self.card_animation.start()

    def _on_card_tick(self, value: object) -> None:
        duration = self.card_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        self.progress = self._anim_from + (self._anim_target - self._anim_from) * settled
        self.update()

    def _on_card_finished(self) -> None:
        if self._anim_target <= 0.5:
            self.progress = 0.0
            self._hover_row = None
            self._hover_copy = False
            self.setVisible(False)
        self.update()

    # ---- 布局 ----
    def _row_rect(self, index: int) -> QRectF:
        top = self.PADDING + index * (self.ROW_HEIGHT + self.ROW_SPACING)
        return QRectF(
            float(self.PADDING),
            float(top),
            float(self.width() - self.PADDING * 2),
            float(self.ROW_HEIGHT),
        )

    def _copy_rect(self, index: int) -> QRectF:
        row = self._row_rect(index)
        size = 24.0
        return QRectF(
            row.right() - 30.0,
            row.center().y() - size / 2,
            size,
            size,
        )

    def _row_at(self, pos: QPoint):
        point = QPointF(pos)
        for index in range(len(self.records)):
            if self._row_rect(index).contains(point):
                return index
        return None

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:
        p = self.progress
        if p <= 0.004 and not self.isVisible():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(_clamp01(p))

        scale = 0.94 + 0.06 * p
        shift_y = (1.0 - _clamp01(p)) * -8.0
        painter.save()
        painter.translate(self.width() / 2.0, 0.0)
        painter.scale(scale, scale)
        painter.translate(-self.width() / 2.0, shift_y)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setBrush(QColor(0, 0, 0))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.drawRoundedRect(rect, 18.0, 18.0)

        for index, record in enumerate(self.records):
            row = self._row_rect(index)
            if index == self._hover_row:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 20))
                painter.drawRoundedRect(row, 10.0, 10.0)
            self._paint_record(painter, index, record, row)

        painter.restore()

    def _paint_record(
        self, painter: QPainter, index: int, record: dict, row: QRectF
    ) -> None:
        copy_rect = self._copy_rect(index)
        icon_center_x = row.left() + 17.0
        content_left = row.left() + 31.0
        content_right = copy_rect.left() - 6.0
        content_width = max(20.0, content_right - content_left)
        icon_center_y = row.center().y()

        if record.get("type") == "image":
            image = record.get("image")
            thumb = QRectF(
                content_left,
                row.center().y() - self.THUMB_HEIGHT / 2.0,
                float(self.THUMB_WIDTH),
                float(self.THUMB_HEIGHT),
            )
            if image is not None:
                path = QPainterPath()
                path.addRoundedRect(thumb, 5.0, 5.0)
                painter.save()
                painter.setClipPath(path)
                painter.drawImage(thumb, image)
                painter.restore()
            painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(thumb, 5.0, 5.0)
            icon_center_y = thumb.center().y()
        else:
            text = record.get("text") or ""
            font = painter.font()
            font.setFamily("Segoe UI")
            font.setPixelSize(12)
            font.setBold(False)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            lines = _wrap_two_lines(text, metrics, content_width)
            line_height = 15.0
            block_height = line_height * max(1, len(lines))
            top = row.center().y() - block_height / 2.0
            painter.setPen(_faded(WHITE, 0.92))
            for line_index, line in enumerate(lines):
                painter.drawText(
                    QRectF(
                        content_left,
                        top + line_index * line_height,
                        content_width,
                        line_height,
                    ),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    line,
                )
            icon_center_y = top + line_height / 2.0

        # 每条记录第一行前的蓝色剪刀图标
        _draw_scissors(
            painter, icon_center_x, icon_center_y, 11.0, _faded(CLIP_BLUE, 0.9)
        )

        hovered = index == self._hover_row and self._hover_copy
        _draw_copy_glyph(
            painter,
            copy_rect.center().x(),
            copy_rect.center().y(),
            13.0,
            _faded(WHITE, 0.95 if hovered else 0.58),
        )

    # ---- 鼠标 ----
    def enterEvent(self, event) -> None:
        self.hover_entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_row = None
        self._hover_copy = False
        self.update()
        self.hover_left.emit()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position().toPoint()
        index = self._row_at(pos)
        if index is None:
            event.accept()
            return
        self.interacted.emit()
        if self._copy_rect(index).contains(QPointF(pos)):
            self._copy_pressed = index
            self.update()
            event.accept()
            return
        self._press_index = index
        self._press_pos = event.globalPosition().toPoint()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        index = self._row_at(pos)
        copy_hover = index is not None and self._copy_rect(index).contains(QPointF(pos))

        if self._press_index is not None and self._copy_pressed is None:
            delta = event.globalPosition().toPoint() - self._press_pos
            if abs(delta.x()) > 4 or abs(delta.y()) > 4:
                start = self._press_index
                self._press_index = None
                self._start_drag(start)
                return

        changed = index != self._hover_row or copy_hover != self._hover_copy
        self._hover_row = index
        self._hover_copy = copy_hover
        if changed:
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._copy_pressed is not None:
            index = self._copy_pressed
            self._copy_pressed = None
            pos = event.position().toPoint()
            if self._row_at(pos) == index and self._copy_rect(index).contains(
                QPointF(pos)
            ):
                if self._copy_handler is not None:
                    self._copy_handler(index)
            self.update()
            event.accept()
            return
        self._press_index = None
        event.accept()

    def _start_drag(self, index: int) -> None:
        if index < 0 or index >= len(self.records):
            return
        record = self.records[index]
        mime = QMimeData()
        if record.get("type") == "image":
            image = record.get("image")
            if image is None:
                return
            mime.setImageData(image)
        else:
            text = record.get("text") or ""
            if not text:
                return
            mime.setText(text)

        drag = QDrag(self)
        drag.setMimeData(mime)
        rect = self._row_rect(index).toRect()
        pixmap = self.grab(rect)
        if not pixmap.isNull():
            drag.setPixmap(pixmap)
            drag.setHotSpot(QPoint(rect.width() // 2, rect.height() // 2))
        self._dragging = True
        drag.exec(Qt.DropAction.CopyAction)
        self._dragging = False
        if not self.geometry().contains(QCursor.pos()):
            self.hover_left.emit()


class ClipMorphOverlay(QWidget):
    """分裂/合并时的液态形变覆盖层：鼠标穿透，只负责绘制过渡形态。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state: dict | None = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setVisible(False)

    def set_state(self, state: dict | None) -> None:
        self.state = state
        if state is None:
            if self.isVisible():
                self.setVisible(False)
            return
        blob = state["blob"]
        island_x = state["island_x"]
        top = state["island_top"]
        left = int(math.floor(min(blob.left(), island_x) - 26))
        right = int(math.ceil(max(blob.right(), island_x + 22) + 8))
        top_edge = int(math.floor(top - 14))
        bottom_edge = int(math.ceil(top + 28 + 14))
        geometry = QRect(left, top_edge, max(1, right - left), max(1, bottom_edge - top_edge))
        if geometry != self.geometry():
            self.setGeometry(geometry)
        if not self.isVisible():
            self.setVisible(True)
            self.raise_()
        self.update()

    def paintEvent(self, event) -> None:
        state = self.state
        if not state:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        ox = float(self.x())
        oy = float(self.y())
        blob = state["blob"].translated(-ox, -oy)
        island_x = float(state["island_x"]) - ox
        cy = float(state["island_top"]) - oy + 14.0
        neck = float(state["neck"])
        bulge = float(state["bulge"])
        content = _clamp01(float(state["content_alpha"]))
        border = _clamp01(float(state["border_alpha"]))
        radius = blob.height() / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0))
        painter.drawRoundedRect(blob, radius, radius)

        # 液态连接颈：靠近主岛时逐渐变粗，分离/吸收后消失
        if neck > 0.02 and blob.right() < island_x + 2.0:
            thickness = max(2.0, 12.0 * neck)
            right = blob.right()
            path = QPainterPath()
            path.moveTo(island_x + 4.0, cy - thickness)
            path.cubicTo(
                island_x - 4.0,
                cy - thickness * 0.92,
                right + 9.0,
                cy - blob.height() * 0.34,
                right + 1.0,
                cy - blob.height() * 0.33,
            )
            path.lineTo(right + 1.0, cy + blob.height() * 0.33)
            path.cubicTo(
                right + 9.0,
                cy + blob.height() * 0.34,
                island_x - 4.0,
                cy + thickness * 0.92,
                island_x + 4.0,
                cy + thickness,
            )
            path.closeSubpath()
            painter.drawPath(path)

        # 主岛左缘的液态凸起
        if bulge > 0.4:
            painter.drawEllipse(
                QPointF(island_x - 1.0, cy),
                bulge,
                min(13.0, bulge + 4.0),
            )

        if border > 0.01:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, int(round(28 * border))), 1))
            painter.drawRoundedRect(blob, radius, radius)

        if content <= 0.01:
            return

        compact = _clamp01(
            (ClipCapsule.CLIP_WIDTH - blob.width())
            / (ClipCapsule.CLIP_WIDTH - ClipCapsule.CIRCLE_WIDTH)
        )
        icon_center = blob.left() + 17.0 + (blob.width() / 2.0 - 17.0) * compact
        _draw_scissors(painter, icon_center, cy, 13.0, _faded(CLIP_BLUE, 0.96 * content))

        preview = state.get("preview") or ""
        text_width = blob.width() - 35.0
        if compact < 0.6 and text_width > 12.0 and preview:
            font = painter.font()
            font.setFamily("Segoe UI")
            font.setPixelSize(11)
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(_faded(WHITE, 0.92 * content))
            shown = painter.fontMetrics().elidedText(
                preview, Qt.TextElideMode.ElideRight, int(text_width)
            )
            painter.drawText(
                QRectF(blob.left() + 27.0, cy - 9.0, text_width, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                shown,
            )


class PomodoroPopup(QWidget):
    """与主岛同风格的提示弹窗：完成提示带按钮，轻提示自动消失。"""

    WIDTH = 300
    HEIGHT = 128

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.progress = 0.0
        self.title_text = ""
        self.message_text = ""
        self.show_button = False
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resize(self.WIDTH, self.HEIGHT)
        self.setVisible(False)

        self.popup_animation = QVariantAnimation(self)
        self.popup_animation.setStartValue(0.0)
        self.popup_animation.setEndValue(1.0)
        self.popup_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.popup_animation.setDuration(320)
        self.popup_animation.valueChanged.connect(self._on_tick)

        self.auto_timer = QTimer(self)
        self.auto_timer.setSingleShot(True)
        self.auto_timer.timeout.connect(self.dismiss)

    def present(
        self,
        title: str,
        message: str,
        x: int,
        y: int,
        button: bool = False,
        auto_ms: int = 0,
    ) -> None:
        self.title_text = title
        self.message_text = message
        self.show_button = button
        self.move(x, y)
        self.progress = 0.0
        self.setVisible(True)
        self.raise_()
        self.popup_animation.stop()
        self.popup_animation.start()
        if auto_ms > 0:
            self.auto_timer.start(auto_ms)
        else:
            self.auto_timer.stop()
        self.update()

    def dismiss(self) -> None:
        self.auto_timer.stop()
        self.popup_animation.stop()
        self.setVisible(False)

    def _on_tick(self, value: object) -> None:
        duration = self.popup_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        self.progress = _clamp01(settled)
        self.update()

    def _button_rect(self) -> QRectF:
        width = 96.0
        height = 28.0
        return QRectF(
            (self.width() - width) / 2.0,
            100.0 - height / 2.0,
            width,
            height,
        )

    def paintEvent(self, event) -> None:
        p = _clamp01(self.progress)
        if p <= 0.004:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(p)

        scale = 0.92 + 0.08 * p
        shift_y = (1.0 - p) * -8.0
        painter.save()
        painter.translate(self.width() / 2.0, 0.0)
        painter.scale(scale, scale)
        painter.translate(-self.width() / 2.0, shift_y)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setBrush(QColor(0, 0, 0))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.drawRoundedRect(rect, 18.0, 18.0)

        title_font = QFont("Segoe UI")
        title_font.setPixelSize(15)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(_faded(WHITE, 0.96))
        painter.drawText(
            QRectF(0.0, 26.0, float(self.width()), 22.0),
            Qt.AlignmentFlag.AlignCenter,
            self.title_text,
        )

        message_font = QFont("Segoe UI")
        message_font.setPixelSize(12)
        message_font.setBold(False)
        painter.setFont(message_font)
        painter.setPen(_faded(WHITE, 0.62))
        painter.drawText(
            QRectF(16.0, 50.0, float(self.width()) - 32.0, 20.0),
            Qt.AlignmentFlag.AlignCenter,
            self.message_text,
        )

        if self.show_button:
            button = self._button_rect()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(CLIP_BLUE)
            painter.drawRoundedRect(button, button.height() / 2.0, button.height() / 2.0)
            button_font = QFont("Segoe UI")
            button_font.setPixelSize(11)
            button_font.setBold(True)
            painter.setFont(button_font)
            painter.setPen(WHITE)
            painter.drawText(button, Qt.AlignmentFlag.AlignCenter, "知道了")
        painter.restore()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.show_button or self._button_rect().contains(
                QPointF(event.position())
            ):
                self.dismiss()
            event.accept()
            return
        super().mousePressEvent(event)


class IslandWindow(QWidget):
    COLLAPSED_SIZE = (200, 28)
    EXPANDED_SIZE = (440, 180)
    RING_SIZE = 62
    COLLAPSED_RING_SIZE = 18

    # 时间文字：收起/展开两态的字号与位移
    HERO_FONT_COLLAPSED = 11.0
    HERO_FONT_EXPANDED = 30.0
    HERO_EXPANDED_OFFSET = 8.0
    DATE_OFFSET = 29.5

    RING_MARGIN = 26
    COLLAPSED_RING_MARGIN = 9

    # 弹簧参数：阻尼偏高、过冲小，偏顺滑有韧性
    SPRING_ZETA = 0.72
    SPRING_OMEGA = 20.0

    # 鼠标离开面板后自动收起的延迟
    AUTO_COLLAPSE_MS = 1500
    # 悬停空白区域自动展开的延迟
    HOVER_EXPAND_MS = 400
    # 悬停电池圆环时的横向拉伸宽度
    EXTENDED_WIDTH = 310
    # 检测外部点击的轮询间隔
    OUTSIDE_CLICK_POLL_MS = 40

    # 播放状态：展开态左上角小时间、收起态加宽并显示歌名
    COLLAPSED_WIDE_WIDTH = 340
    MEDIA_TIME_FONT = 12.0
    MEDIA_TIME_X = 24.0
    MEDIA_TIME_Y = 28.0
    MARQUEE_INTERVAL_MS = 50

    # 收起播放态：歌名左侧专辑封面、右侧音量波形
    PILL_COVER_SIZE = 18.0
    PILL_CONTENT_GAP = 18.0
    PILL_WAVE_BARS = 5
    PILL_WAVE_BAR_W = 2.2
    PILL_WAVE_GAP = 1.75
    PILL_WAVE_WIDTH = 18.0
    PILL_WAVE_RIGHT = 37.0
    PILL_WAVE_MIN_H = 3.0
    PILL_WAVE_MAX_H = 18.0
    WAVE_OMEGAS = (8.0, 10.6, 9.2, 11.8, 8.6)
    WAVE_PHASES = (0.0, 1.1, 2.3, 0.7, 3.1)

    # 音乐卡片横向布局（参考手机音乐卡片比例）：左侧封面，右侧歌名/歌手 → 进度条 → 控制行
    MEDIA_COVER_W = 84.0
    MEDIA_COVER_H = 72.0
    MEDIA_COVER_X = 22.0
    MEDIA_COVER_Y = 20.0
    MEDIA_COVER_RADIUS = 14.0
    MEDIA_CARD_PADDING = 22.0
    MEDIA_INFO_GAP = 16.0
    MEDIA_TITLE_Y = 36.0
    MEDIA_ARTIST_Y = 58.0
    MEDIA_BAR_Y = 112.0
    MEDIA_BAR_H = 3.0
    MEDIA_PROGRESS_TIME_FONT = 11.0
    MEDIA_BUTTON_GAP = 88.0
    MEDIA_BUTTON_Y = 150.0
    MEDIA_BUTTON_SIZE = 18.0
    MEDIA_CLOCK_FONT = 12.0
    MEDIA_BTN_HOVER_SCALE = 0.06

    # 番茄钟卡片：在 440×180 展开面板内纵向排布
    POMODORO_DEFAULT_SECONDS = 25 * 60
    POMODORO_MAX_SECONDS = 99 * 3600 + 59 * 60 + 59
    POMODORO_PRESETS = (5, 10, 25, 45, 60)
    POMODORO_TUNE_SMALL = 300
    POMODORO_TUNE_BIG = 1800
    POMODORO_GAP = PomodoroCapsule.GAP
    POMODORO_TITLE_X = 20.0
    POMODORO_TITLE_Y = 18.0
    POMODORO_TIME_W = 236.0
    POMODORO_TIME_H = 42.0
    POMODORO_TIME_Y = 50.0
    POMODORO_END_Y = 82.0
    POMODORO_CHIP_H = 22.0
    POMODORO_PRESET_W = 48.0
    POMODORO_PRESET_GAP = 8.0
    POMODORO_PRESET_Y = 104.0
    POMODORO_TUNE_W = 62.0
    POMODORO_TUNE_GAP = 8.0
    POMODORO_TUNE_Y = 131.0
    POMODORO_BUTTON_H = 24.0
    POMODORO_BUTTON_Y = 159.0
    POMODORO_START_W = 120.0
    POMODORO_CANCEL_W = 96.0
    POMODORO_BUTTON_GAP = 12.0

    # 附属剪贴胶囊：贴在收起胶囊左侧，与主胶囊共同作为一组保持顶部居中
    CLIP_WIDTH = ClipCapsule.CLIP_WIDTH
    CLIP_GAP = ClipCapsule.CLIP_GAP
    CLIP_MAX_RECORDS = ClipHistoryCard.MAX_RECORDS
    CLIP_CARD_GAP = 8
    CLIP_CARD_HIDE_MS = 220
    CLIP_CIRCLE_WIDTH = ClipCapsule.CIRCLE_WIDTH

    # 剪贴胶囊空闲时序（秒）：10s 缩为小圆、30s 合并隐藏、80s 简化为圆点
    CLIP_SHRINK_S = 10.0
    CLIP_HIDE_S = 30.0
    CLIP_DOT_S = 80.0
    # 主岛左侧剪贴指示器：中心距左边缘、命中半径
    CLIP_INDICATOR_LEFT = 13.0
    CLIP_INDICATOR_HIT = 9.5
    # 细胞分裂 / 合并动画时长
    CLIP_SPLIT_MS = 460
    CLIP_MERGE_MS = 380

    def __init__(self) -> None:
        super().__init__()
        self.expanded = False
        self.spring_p = 0.0
        self.battery = None
        self.media = None
        self.card_p = 0.0
        self._card_from = 0.0
        self._card_to = 0.0
        self.time_short = ""
        self.time_full = ""
        self.date_text = ""
        self._hero_from = 0.0
        self._hero_to = 0.0
        self._hero_duration = 0.4
        self.extend_p = 0.0
        self._extend_from = 0.0
        self._extend_to = 0.0
        self._hover_zone = "none"
        self._media_stamp = 0.0
        self._hover_btn = None
        self._btn_hover_p = 0.0
        self._btn_hover_from = 0.0
        self._btn_hover_to = 0.0
        # 专辑封面与切歌交叉淡入状态
        self._cover_image = None
        self._prev_cover = None
        self._prev_title = ""
        self._prev_artist = ""
        self._media_swap_p = 1.0
        # 音量波形：每根柱子的高度与速度，配合系统音量做弹簧跳动
        self._wave_heights = [self.PILL_WAVE_MIN_H] * self.PILL_WAVE_BARS
        self._wave_velocities = [0.0] * self.PILL_WAVE_BARS
        self._wave_phase = 0.0
        self._volume_level = 0.55
        self._volume_endpoint = None
        self._volume_failures = 0
        # 音柱主题色：按曲目缓存封面主色，切歌才重新聚类
        self._wave_stops = WAVE_FALLBACK_STOPS
        self._wave_color_key = ""
        self._wave_color_pending = False
        self._wave_color_cache: dict = {}
        self._bar_hover = False
        self._seeking = False
        self._seek_ms = 0
        self.pill_p = 0.0
        self._pill_from = 0.0
        self._pill_to = 0.0
        self.music_p = 0.0
        self._music_from = 0.0
        self._music_to = 0.0
        self.anchor_x = None
        self._drag_pending = False
        self._dragging = False
        self._press_global = None
        self._press_geom = None
        self._drag_vx = 0.0
        self._drag_last_x = 0.0
        self._drag_last_t = 0.0
        self._snap_from = 0.0
        self._snap_to = 0.0
        self._center_hint = False
        self._marquee_elapsed = 0.0
        self._marquee_duration = 0.0
        self.clip_records: list[dict] = []
        self.clip_p = 0.0
        self._clip_from = 0.0
        self._clip_to = 0.0
        self._clip_ignore_until = 0.0
        self._clip_shift_from = 0.0
        self._clip_shift_to = 0.0
        self.clip_stage = "none"
        self.clip_width_p = 0.0
        self._clip_width_from = 0.0
        self._clip_width_to = 0.0
        self.clip_indicator_p = 0.0
        self._indicator_from = 0.0
        self._indicator_to = 0.0
        self._clip_morph_kind = None
        self._clip_merge_start = QRect()
        self._clip_idle_since = time.monotonic()
        # 番茄钟：设定时长、运行状态与卡片显隐
        self.pomo_seconds = self.POMODORO_DEFAULT_SECONDS
        self.pomo_running = False
        self.pomo_remaining = 0.0
        self._pomo_total = 0
        self._pomo_deadline = 0.0
        self._pomo_card_open = False
        self.pomo_card_p = 0.0
        self._pomo_card_from = 0.0
        self._pomo_card_to = 0.0
        self._pomo_hover = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

        self._create_animations()

        self.auto_collapse_timer = QTimer(self)
        self.auto_collapse_timer.setSingleShot(True)
        self.auto_collapse_timer.setInterval(self.AUTO_COLLAPSE_MS)
        self.auto_collapse_timer.timeout.connect(self._auto_collapse)

        self.hover_expand_timer = QTimer(self)
        self.hover_expand_timer.setSingleShot(True)
        self.hover_expand_timer.setInterval(self.HOVER_EXPAND_MS)
        self.hover_expand_timer.timeout.connect(self._hover_expand)

        # 展开时轮询鼠标左键，检测窗口外的点击
        self.outside_click_timer = QTimer(self)
        self.outside_click_timer.setInterval(self.OUTSIDE_CLICK_POLL_MS)
        self.outside_click_timer.timeout.connect(self._poll_outside_click)
        self._left_down = False

        # 停靠过位置的胶囊：单击延迟到双击判定之后再展开
        self.click_timer = QTimer(self)
        self.click_timer.setSingleShot(True)
        self.click_timer.setInterval(240)
        self.click_timer.timeout.connect(self._click_expand)
        self._expand_click_stamp = 0.0

        # 音乐卡片可见时按 30fps 重绘，保证进度条平滑推进
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(33)
        self.progress_timer.timeout.connect(self.update)

        # 收起态歌名超出宽度时滚动
        self.marquee_timer = QTimer(self)
        self.marquee_timer.setInterval(self.MARQUEE_INTERVAL_MS)
        self.marquee_timer.timeout.connect(self._on_marquee_tick)

        # 收起播放态：音量波形平滑跳动（约 30fps，仅在胶囊可见时运行）
        self.wave_timer = QTimer(self)
        self.wave_timer.setInterval(33)
        self.wave_timer.timeout.connect(self._on_wave_tick)

        # 系统媒体音量轮询（pycaw 读取主音量，读不到时保持上一次数值）
        self.volume_timer = QTimer(self)
        self.volume_timer.setInterval(400)
        self.volume_timer.timeout.connect(self._poll_volume)
        self.volume_timer.start()

        self.clock = QTimer(self)
        self.clock.timeout.connect(self.update_time)
        self.clock.start(1000)
        self.update_time()

        self.setGeometry(self._target_geometry(*self.COLLAPSED_SIZE))

        self.battery_worker = BatteryWorker(self)
        self.battery_worker.updated.connect(self._on_battery_updated)
        self.battery_worker.start()

        self.palette_worker = PaletteWorker(self)
        self.palette_worker.ready.connect(self._on_wave_palette_ready)
        self.palette_worker.start()

        self.media_worker = MediaWorker(self)
        self.media_worker.updated.connect(self._on_media_updated)
        self.media_worker.start()

        self._create_clip_ui()
        self._create_pomodoro_ui()

        # 全局 Alt 双击监听：提前结束番茄钟
        self.alt_watcher = AltDoubleTapWatcher(self)
        self.alt_watcher.alt_double_tapped.connect(self._on_alt_double_tapped)
        self.alt_watcher.start()

    def _create_clip_ui(self) -> None:
        self.clip_capsule = ClipCapsule(self)
        self.clip_capsule.entered.connect(self._on_clip_capsule_enter)
        self.clip_capsule.left.connect(self._on_clip_capsule_leave)

        self.clip_card = ClipHistoryCard(self)
        self.clip_card.set_copy_handler(self._copy_clip_record)
        self.clip_card.hover_entered.connect(self._on_clip_card_enter)
        self.clip_card.hover_left.connect(self._on_clip_card_leave)
        self.clip_card.interacted.connect(self._reset_clip_idle)
        # 历史卡片左边界：None 表示跟随剪贴胶囊左缘，数值表示固定左缘
        self._clip_card_anchor = None

        self.clip_morph = ClipMorphOverlay(self)

        self.clip_hide_timer = QTimer(self)
        self.clip_hide_timer.setSingleShot(True)
        self.clip_hide_timer.setInterval(self.CLIP_CARD_HIDE_MS)
        self.clip_hide_timer.timeout.connect(self._hide_clip_card_if_needed)

        # 剪贴胶囊自身的空闲时序：缩小 → 合并隐藏 → 简化为圆点
        self.clip_idle_timer = QTimer(self)
        self.clip_idle_timer.setInterval(400)
        self.clip_idle_timer.timeout.connect(self._on_clip_idle_tick)
        self.clip_idle_timer.start()

        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)

    def _create_pomodoro_ui(self) -> None:
        self.pomo_capsule = PomodoroCapsule(self)
        self.pomo_capsule.double_clicked.connect(self._toggle_pomodoro_card)

        self.pomo_popup = PomodoroPopup(self)

        self.pomo_edit = QLineEdit(self)
        self.pomo_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        edit_font = QFont("Consolas")
        edit_font.setPixelSize(30)
        edit_font.setBold(True)
        self.pomo_edit.setFont(edit_font)
        self.pomo_edit.setStyleSheet(
            "QLineEdit{background:rgba(255,255,255,16);"
            "border:1px solid rgba(74,158,255,190);border-radius:10px;"
            "color:#ffffff;selection-background-color:rgba(74,158,255,130);}"
        )
        self.pomo_edit.setMaxLength(12)
        self.pomo_edit.setVisible(False)
        self.pomo_edit.returnPressed.connect(self._commit_pomo_edit)
        self.pomo_edit.editingFinished.connect(self._commit_pomo_edit)
        self.pomo_edit.installEventFilter(self)

        self.pomo_timer = QTimer(self)
        self.pomo_timer.setInterval(200)
        self.pomo_timer.timeout.connect(self._on_pomodoro_tick)

    # ---- 剪贴板监听 ----
    def _on_clipboard_changed(self) -> None:
        # 程序内写入剪贴板（复制按钮）不回流到历史
        if time.monotonic() < self._clip_ignore_until:
            return
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if mime is None:
            return

        if mime.hasImage():
            image = clipboard.image()
            if image is None or image.isNull():
                return
            record = {"type": "image", "image": image, "key": image.cacheKey()}
            same = (
                lambda item: item.get("type") == "image"
                and item.get("key") == record["key"]
            )
        elif mime.hasText():
            text = mime.text()
            if not text:
                return
            compact = " ".join(text.split())
            if not compact:
                return
            record = {"type": "text", "text": text.strip(), "key": compact}
            same = (
                lambda item: item.get("type") == "text"
                and item.get("key") == compact
            )
        else:
            return

        # 已存在相同内容时移到最前，避免历史里堆积重复项
        for index, item in enumerate(self.clip_records):
            if same(item):
                self.clip_records.pop(index)
                break
        self.clip_records.insert(0, record)
        del self.clip_records[self.CLIP_MAX_RECORDS:]

        self.clip_capsule.set_preview(self._clip_preview())
        if self.clip_card.isVisible():
            self.clip_card.set_records(self.clip_records)
            self.clip_card.move(*self._clip_card_position(self._clip_card_anchor))

        self._reset_clip_idle()
        self._present_new_clip()

    def _present_new_clip(self) -> None:
        """新剪贴内容：重置计时并回到完整展示状态。"""
        if self.expanded:
            self._set_clip_stage("full")
            self._update_clip_target()
            return
        if self._clip_morph_kind == "split":
            self.clip_capsule.set_preview(self._clip_preview())
            return
        if self.clip_stage in ("none", "icon", "dot"):
            self._start_clip_split()
        else:
            self._set_clip_stage("full")
            self._update_clip_target()

    def _clip_preview(self) -> str:
        if not self.clip_records:
            return ""
        record = self.clip_records[0]
        if record.get("type") == "image":
            return "图片…"
        text = " ".join((record.get("text") or "").split())
        if not text:
            return "…"
        return text[:3] + "…"

    def _clip_capsule_width(self) -> float:
        span = self.CLIP_WIDTH - self.CLIP_CIRCLE_WIDTH
        return self.CLIP_WIDTH - span * _clamp01(self.clip_width_p)

    def _pomodoro_extra(self) -> float:
        """番茄钟胶囊占用主岛左侧的额外宽度。"""
        if not hasattr(self, "pomo_capsule") or not self.pomo_capsule.isVisible():
            return 0.0
        return self.POMODORO_GAP + PomodoroCapsule.WIDTH

    def _clip_extra(self) -> float:
        """胶囊组占用的左侧额外宽度，用于避免整组越出屏幕。"""
        extra = self._pomodoro_extra()
        if not self.clip_records or self.clip_stage not in ("full", "circle"):
            return extra
        return extra + self.CLIP_GAP + self._clip_capsule_width()

    def _update_clip_target(self) -> None:
        visible = bool(
            self.clip_records
            and not self.expanded
            and self.clip_stage in ("full", "circle")
            and self._clip_morph_kind != "split"
        )
        target = 1.0 if visible else 0.0
        if not visible:
            self.clip_hide_timer.stop()
            self.clip_card.close_animated()
        if (
            abs(self._clip_to - target) < 0.001
            and self.clip_animation.state() == QVariantAnimation.State.Running
        ):
            return
        self.clip_animation.stop()
        self._clip_from = self.clip_p
        self._clip_to = target
        self.clip_animation.start()

    def _on_clip_tick(self, value: object) -> None:
        duration = self.clip_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        self.clip_p = self._clip_from + (self._clip_to - self._clip_from) * settled
        self.clip_capsule.set_progress(self.clip_p)
        self._sync_clip_windows()

    # ---- 形态切换与空闲时序 ----
    def _reset_clip_idle(self) -> None:
        self._clip_idle_since = time.monotonic()

    def _on_clip_idle_tick(self) -> None:
        if not self.clip_records or self._clip_morph_kind or self.expanded:
            return
        if self._drag_pending or self._dragging:
            return
        pos = QCursor.pos()
        if self.clip_capsule.isVisible() and self.clip_capsule.geometry().contains(pos):
            self._reset_clip_idle()
            return
        if self.clip_card.isVisible() and self.clip_card.geometry().contains(pos):
            self._reset_clip_idle()
            return
        if self.clip_stage in ("icon", "dot") and self._clip_indicator_hit(
            self.mapFromGlobal(pos)
        ):
            self._reset_clip_idle()
            return

        elapsed = time.monotonic() - self._clip_idle_since
        if self.clip_stage in ("full", "circle") and elapsed >= self.CLIP_HIDE_S:
            self._start_clip_merge()
        elif self.clip_stage == "full" and elapsed >= self.CLIP_SHRINK_S:
            self._set_clip_stage("circle")
        elif self.clip_stage == "icon" and elapsed >= self.CLIP_DOT_S:
            self._set_clip_stage("dot")

    def _set_clip_stage(self, stage: str) -> None:
        if stage == self.clip_stage:
            return
        self.clip_stage = stage
        if stage == "full":
            self._animate_clip_width(0.0)
            self._animate_indicator(0.0)
        elif stage == "circle":
            self._animate_clip_width(1.0)
        elif stage == "icon":
            self._animate_indicator(1.0)
        elif stage == "dot":
            self._animate_indicator(0.0)
        self._update_clip_target()
        self.update()

    def _animate_clip_width(self, target: float) -> None:
        if (
            abs(self._clip_width_to - target) < 0.001
            and self.clip_width_animation.state() == QVariantAnimation.State.Running
        ):
            return
        self.clip_width_animation.stop()
        self._clip_width_from = self.clip_width_p
        self._clip_width_to = target
        self.clip_width_animation.start()

    def _on_clip_width_tick(self, value: object) -> None:
        duration = self.clip_width_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        self.clip_width_p = self._clip_width_from + (
            self._clip_width_to - self._clip_width_from
        ) * settled
        self._sync_clip_windows()
        self._recenter_for_clip_width()
        self.update()

    def _recenter_for_clip_width(self) -> None:
        """胶囊缩放时保持整组顶部居中。"""
        if self.expanded or self._drag_pending or self._dragging or self._clip_morph_kind:
            return
        if self.geometry_animation.state() == QVariantAnimation.State.Running:
            return
        if self.snap_animation.state() == QVariantAnimation.State.Running:
            return
        if self.pulse_animation.state() == QVariantAnimation.State.Running:
            return
        geometry = self._target_geometry(self.width(), self.height())
        if geometry.x() != self.x():
            self.setGeometry(geometry.x(), self.y(), self.width(), self.height())

    def _animate_indicator(self, target: float) -> None:
        if (
            abs(self._indicator_to - target) < 0.001
            and self.clip_indicator_animation.state() == QVariantAnimation.State.Running
        ):
            return
        self.clip_indicator_animation.stop()
        self._indicator_from = self.clip_indicator_p
        self._indicator_to = target
        self.clip_indicator_animation.start()

    def _on_indicator_tick(self, value: object) -> None:
        duration = self.clip_indicator_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        self.clip_indicator_p = self._indicator_from + (
            self._indicator_to - self._indicator_from
        ) * settled
        self.update()

    def _clip_indicator_center_x(self) -> float:
        return self.CLIP_INDICATOR_LEFT

    def _clip_indicator_hit(self, pos: QPoint) -> bool:
        if self.expanded or self._clip_morph_kind:
            return False
        if self.clip_stage not in ("icon", "dot"):
            return False
        center_x = self._clip_indicator_center_x()
        center_y = self.height() / 2.0
        return (pos.x() - center_x) ** 2 + (pos.y() - center_y) ** 2 <= (
            self.CLIP_INDICATOR_HIT ** 2
        )

    # ---- 细胞分裂 / 合并动画 ----
    def _start_clip_split(self) -> None:
        if not self.clip_records or self.expanded:
            return
        self._cancel_clip_morph()
        self.clip_hide_timer.stop()
        self.clip_card.close_animated()
        self.clip_stage = "full"
        self.clip_width_p = 0.0
        self._clip_width_from = 0.0
        self._clip_width_to = 0.0
        self.clip_animation.stop()
        self.clip_p = 0.0
        self._clip_to = 0.0
        self.clip_indicator_animation.stop()
        self.clip_indicator_p = 0.0
        self._indicator_from = 0.0
        self._indicator_to = 0.0
        self.clip_capsule.set_progress(0.0)
        self._clip_morph_kind = "split"
        self._sync_clip_windows()
        self.clip_morph_animation.stop()
        self.clip_morph_animation.setDuration(self.CLIP_SPLIT_MS)
        self.clip_morph_animation.start()
        self._refresh_clip_layout_shift()
        self.update()

    def _start_clip_merge(self) -> None:
        if not self.clip_records or self.expanded or self._clip_morph_kind:
            return
        if self.clip_stage not in ("full", "circle"):
            return
        self.clip_hide_timer.stop()
        self.clip_card.close_animated()
        self._clip_merge_start = QRect(self.clip_capsule.geometry())
        self.clip_animation.stop()
        self.clip_p = 0.0
        self._clip_to = 0.0
        self.clip_capsule.set_progress(0.0)
        self.clip_stage = "icon"
        self._clip_morph_kind = "merge"
        self.clip_morph_animation.stop()
        self.clip_morph_animation.setDuration(self.CLIP_MERGE_MS)
        self.clip_morph_animation.start()
        self._refresh_clip_layout_shift()
        self.update()

    def _cancel_clip_morph(self) -> None:
        if not self._clip_morph_kind:
            return
        self.clip_morph_animation.stop()
        self._clip_morph_kind = None
        self.clip_morph.set_state(None)

    def _on_clip_morph_tick(self, value: object) -> None:
        if not self._clip_morph_kind:
            return
        duration = self.clip_morph_animation.duration() / 1000
        elapsed = float(value) * duration
        q = _spring_ease(elapsed) / _spring_ease(duration)
        self._update_clip_morph(q)

    def _update_clip_morph(self, q: float) -> None:
        main_left = float(self.x())
        main_top = float(self.y())
        preview = self._clip_preview()
        if self._clip_morph_kind == "split":
            # 凸起 → 拉长 → 分离 → 弹性落到目标位置
            width = 36.0 + (self.CLIP_WIDTH - 36.0) * _clamp01(q)
            start_center = main_left + 4.0
            target_center = (
                main_left - self._pomodoro_extra() - self.CLIP_GAP - self.CLIP_WIDTH / 2.0
            )
            center = start_center + (target_center - start_center) * _clamp(q, -0.1, 1.12)
            neck = _clamp01(1.0 - q * 2.4)
            bulge = 10.0 * (1.0 - _clamp01(q * 1.7))
            content = _clamp01((q - 0.38) / 0.35)
            border = _clamp01((q - 0.3) / 0.35)
            blob_width = width
        else:
            # 向主岛靠拢 → 吸附 → 缩短融入
            start = self._clip_merge_start
            start_center = start.x() + start.width() / 2.0
            start_width = float(max(1, start.width()))
            qr = _clamp01(q)
            blob_width = start_width + (8.0 - start_width) * qr
            target_center = main_left + 2.0
            center = start_center + (target_center - start_center) * _clamp(q, -0.05, 1.0)
            neck = _clamp01((q - 0.25) / 0.35) * (
                1.0 - _clamp01((q - 0.82) / 0.18)
            )
            bulge = 9.0 * math.sin(math.pi * qr)
            content = 1.0 - _clamp01(q * 2.0)
            border = 1.0 - _clamp01((q - 0.35) / 0.4)

        blob = QRectF(center - blob_width / 2.0, main_top, blob_width, 28.0)
        self.clip_morph.set_state(
            {
                "blob": blob,
                "island_x": main_left,
                "island_top": main_top,
                "neck": neck,
                "bulge": bulge,
                "content_alpha": content,
                "border_alpha": border,
                "preview": preview,
            }
        )

    def _on_clip_morph_finished(self) -> None:
        kind = self._clip_morph_kind
        self._clip_morph_kind = None
        self.clip_morph.set_state(None)
        if kind == "split":
            if self.expanded:
                self.clip_animation.stop()
                self.clip_p = 0.0
                self._clip_to = 0.0
                self.clip_capsule.set_progress(0.0)
            else:
                self.clip_animation.stop()
                self.clip_p = 1.0
                self._clip_to = 1.0
                self._clip_from = 1.0
                self.clip_capsule.set_progress(1.0)
                self._sync_clip_windows()
                self._refresh_clip_layout_shift()
        elif kind == "merge":
            self._animate_indicator(1.0)
            self._refresh_clip_layout_shift()
        self.update()

    def _on_geometry_finished(self) -> None:
        # 收起完成后再校准一次：剪贴胶囊在动画期间出现时整组仍保持居中
        if not self.expanded and not self._drag_pending and not self._dragging:
            self._refresh_clip_layout_shift()

    def _refresh_clip_layout_shift(self) -> None:
        """剪贴胶囊出现/消失时，让整组平滑地重新居中。"""
        if self.expanded or self._drag_pending or self._dragging:
            return
        if (
            self.geometry_animation.state() == QVariantAnimation.State.Running
            or self.snap_animation.state() == QVariantAnimation.State.Running
        ):
            return
        target = float(self._collapsed_left())
        if abs(target - self.x()) < 1.0:
            return
        self.clip_shift_animation.stop()
        self._clip_shift_from = float(self.x())
        self._clip_shift_to = target
        self.clip_shift_animation.start()

    def _on_clip_shift_tick(self, value: object) -> None:
        if self.expanded or self._dragging or self._drag_pending:
            return
        duration = self.clip_shift_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        x = self._clip_shift_from + (self._clip_shift_to - self._clip_shift_from) * settled
        if int(round(x)) != self.x():
            self.setGeometry(int(round(x)), self.y(), self.width(), self.height())

    def _sync_clip_windows(self) -> None:
        if not hasattr(self, "clip_capsule"):
            return
        width = int(round(self._clip_capsule_width()))
        height = ClipCapsule.CLIP_HEIGHT
        if hasattr(self, "pomo_capsule"):
            pomo_width = PomodoroCapsule.WIDTH
            pomo_x = self.x() - self.POMODORO_GAP - pomo_width
            self.pomo_capsule.set_frame(
                pomo_x, self.y(), pomo_width, PomodoroCapsule.HEIGHT
            )
        if self.expanded:
            capsule_x = self.clip_capsule.x()
        else:
            capsule_x = int(
                round(self.x() - self.CLIP_GAP - width - self._pomodoro_extra())
            )
        self.clip_capsule.set_frame(capsule_x, self.y(), width, height)
        if self.clip_card.isVisible() and not self.clip_card.is_dragging():
            self.clip_card.move(*self._clip_card_position(self._clip_card_anchor))

    def _clip_card_position(
        self, anchor_left: float | None = None
    ) -> tuple[int, int]:
        area = self._screen_area()
        margin = self.EDGE_MARGIN
        card_width = self.clip_card.width()
        if anchor_left is None:
            # 与剪贴胶囊左边界对齐
            anchor_left = float(self.clip_capsule.x())
        x = _clamp(
            anchor_left,
            float(area.x() + margin),
            float(area.x() + area.width() - card_width - margin),
        )
        y = self.y() + ClipCapsule.CLIP_HEIGHT + self.CLIP_CARD_GAP
        return int(round(x)), int(y)

    def _show_clip_card(self, anchor_left: float | None = None) -> None:
        if not self.clip_records or self.expanded:
            return
        self._clip_card_anchor = anchor_left
        self.clip_card.set_records(self.clip_records)
        self.clip_card.open_at(*self._clip_card_position(anchor_left))

    def _on_clip_capsule_enter(self) -> None:
        self._reset_clip_idle()
        self.clip_hide_timer.stop()
        self.hover_expand_timer.stop()
        self._set_extension(False)
        self._show_clip_card()

    def _on_clip_capsule_leave(self) -> None:
        if self.clip_card.is_dragging():
            return
        self.clip_hide_timer.start()

    def _on_clip_card_enter(self) -> None:
        self._reset_clip_idle()
        self.clip_hide_timer.stop()

    def _on_clip_card_leave(self) -> None:
        if self.clip_card.is_dragging():
            return
        self.clip_hide_timer.start()

    def _hide_clip_card_if_needed(self) -> None:
        if self.clip_card.is_dragging():
            return
        pos = QCursor.pos()
        if self.clip_capsule.isVisible() and self.clip_capsule.geometry().contains(pos):
            return
        if self.clip_card.isVisible() and self.clip_card.geometry().contains(pos):
            return
        if self.clip_stage in ("icon", "dot") and self._clip_indicator_hit(
            self.mapFromGlobal(pos)
        ):
            return
        self.clip_card.close_animated()

    def _copy_clip_record(self, index: int) -> None:
        if index < 0 or index >= len(self.clip_records):
            return
        self._reset_clip_idle()
        record = self.clip_records[index]
        clipboard = QApplication.clipboard()
        self._clip_ignore_until = time.monotonic() + 0.5
        if record.get("type") == "image":
            image = record.get("image")
            if image is not None and not image.isNull():
                clipboard.setImage(image)
        else:
            text = record.get("text") or ""
            if text:
                clipboard.setText(text)
        self.reset_auto_collapse()

    def reset_auto_collapse(self) -> None:
        """复制剪贴记录后重置自动收起倒计时。"""
        if self.expanded:
            self.auto_collapse_timer.start()

    def _on_media_updated(self, data: object) -> None:
        previous = self.media if isinstance(self.media, dict) else {}
        self.media = data if isinstance(data, dict) else None
        self._media_stamp = time.monotonic()
        self._sync_media_swap(previous)
        self._update_card_target()
        self._update_pill_target()
        self._update_music_target()
        self._update_marquee()
        self._sync_wave_palette()
        self._sync_wave_timer()

    def _sync_wave_palette(self) -> None:
        """切歌时切换到该曲目的音柱主题色；封面到达后交给后台线程取色。"""
        media = self.media if isinstance(self.media, dict) else {}
        key = f"{media.get('title') or ''}\x1f{media.get('artist') or ''}"
        cover = media.get("cover")

        if key != self._wave_color_key:
            self._wave_color_key = key
            self._wave_color_pending = False
            self._wave_stops = self._wave_color_cache.get(key, WAVE_FALLBACK_STOPS)
            self.update()

        if (
            cover is not None
            and not cover.isNull()
            and not self._wave_color_pending
            and key not in self._wave_color_cache
        ):
            self._wave_color_pending = True
            self.palette_worker.request(key, cover)

    def _on_wave_palette_ready(self, key: str, stops: object) -> None:
        """后台取色完成：写入内存缓存，仅当仍是当前曲目时替换渐变。"""
        palette = stops if isinstance(stops, tuple) else WAVE_FALLBACK_STOPS
        if key != self._wave_color_key:
            return
        self._wave_color_cache[key] = palette
        if len(self._wave_color_cache) > 48:
            for stale in list(self._wave_color_cache)[:-32]:
                self._wave_color_cache.pop(stale, None)
        self._wave_color_pending = False
        self._wave_stops = palette
        self.update()

    def _sync_media_swap(self, previous: dict) -> None:
        """切歌或封面更新时记录旧内容，供绘制阶段交叉淡入。"""
        current = self.media if isinstance(self.media, dict) else {}
        new_cover = current.get("cover")
        old_key = (
            (previous.get("title") or "").strip(),
            (previous.get("artist") or "").strip(),
        )
        new_key = (
            (current.get("title") or "").strip(),
            (current.get("artist") or "").strip(),
        )

        cover_changed = False
        if new_cover is None:
            cover_changed = self._cover_image is not None
        elif self._cover_image is None:
            cover_changed = True
        elif new_cover.cacheKey() != self._cover_image.cacheKey():
            cover_changed = True

        if new_key == old_key and not cover_changed:
            return

        self._prev_cover = self._cover_image
        self._prev_title = old_key[0]
        self._prev_artist = old_key[1]
        self._cover_image = new_cover
        self._start_media_swap()

    def _start_media_swap(self) -> None:
        self.media_swap_animation.stop()
        self._media_swap_p = 0.0
        self.media_swap_animation.start()
        self.update()

    def _on_media_swap_tick(self, value: object) -> None:
        duration = self.media_swap_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = _spring_ease(elapsed) / _spring_ease(duration)
        self._media_swap_p = _clamp01(settled)
        self.update()

    def _update_music_target(self) -> None:
        playing = bool(self.media and self.media.get("playing"))
        # 有歌曲信息且处于收起态（或仍在播放）时，时间靠左与封面歌名同一行
        target = (
            1.0 if (self._has_song_info() and (playing or not self.expanded)) else 0.0
        )
        if abs(self._music_to - target) < 0.001 and self.music_animation.state() == QVariantAnimation.State.Running:
            return
        self.music_animation.stop()
        self._music_from = self.music_p
        self._music_to = target
        self.music_animation.start()

    def _on_music_tick(self, value: object) -> None:
        duration = self.music_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self.music_p = self._music_from + (self._music_to - self._music_from) * settled
        self.update()

    def _update_pill_target(self) -> None:
        target = 1.0 if (self._has_song_info() and not self.expanded) else 0.0
        if abs(self._pill_to - target) < 0.001 and self.pill_animation.state() == QVariantAnimation.State.Running:
            return
        self.pill_animation.stop()
        self._pill_from = self.pill_p
        self._pill_to = target
        self.pill_animation.start()

    def _on_pill_tick(self, value: object) -> None:
        duration = self.pill_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self.pill_p = self._pill_from + (self._pill_to - self._pill_from) * settled
        self._update_marquee()
        self._sync_wave_timer()
        self.update()

    def _pill_title(self) -> str:
        return (self.media.get("title") or "").strip() if self.media else ""

    def _has_song_info(self) -> bool:
        """是否有可展示的歌曲信息：暂停时也保留封面与歌名，不收回基础胶囊。"""
        media = self.media if isinstance(self.media, dict) else {}
        cover = media.get("cover")
        if cover is not None and not cover.isNull():
            return True
        return bool((media.get("title") or "").strip())

    def _pill_layout(self) -> tuple[QRectF, QRectF, float]:
        """收起播放态：封面、歌名、波形整组在胶囊内居中，间距约等于圆环宽度。"""
        title = self._pill_title()
        text_font = QFont("Segoe UI")
        text_font.setPixelSize(11)
        natural = (
            float(QFontMetrics(text_font).horizontalAdvance(title)) if title else 0.0
        )

        time_font = QFont("Segoe UI")
        time_font.setPixelSize(int(self.MEDIA_TIME_FONT))
        time_font.setBold(True)
        time_width = float(
            QFontMetrics(time_font).horizontalAdvance(self.time_short or "00:00")
        )

        left = self.MEDIA_TIME_X + time_width + 10.0
        right = float(self.width()) - self.PILL_WAVE_RIGHT
        gap = self.PILL_CONTENT_GAP
        max_text = max(
            0.0,
            right - left - self.PILL_COVER_SIZE - self.PILL_WAVE_WIDTH - gap * 2.0,
        )
        text_width = min(natural, max_text)
        group_width = (
            self.PILL_COVER_SIZE + gap + text_width + gap + self.PILL_WAVE_WIDTH
        )
        # 整组以胶囊中心对齐，歌名因此真正居中；长歌名再限制在可用区域内
        group_left = _clamp(
            float(self.width()) / 2.0 - group_width / 2.0,
            left,
            max(left, right - group_width),
        )

        height = float(self.height())
        cover_rect = QRectF(
            group_left,
            (height - self.PILL_COVER_SIZE) / 2.0,
            self.PILL_COVER_SIZE,
            self.PILL_COVER_SIZE,
        )
        song_rect = QRectF(
            group_left + self.PILL_COVER_SIZE + gap,
            0.0,
            text_width,
            height,
        )
        wave_left = song_rect.right() + gap
        return song_rect, cover_rect, wave_left

    def _pill_song_rect(self) -> QRectF:
        """收起播放态的歌名区域：封面右侧、音量波形左侧。"""
        return self._pill_layout()[0]

    def _marquee_max_width(self) -> float:
        """歌名最多可显示的宽度，超出即滚动。"""
        return self._pill_song_rect().width()

    def _update_marquee(self) -> None:
        title = self._pill_title()
        needed = bool(
            title
            and self._has_song_info()
            and not self.expanded
            and self.pill_p > 0.5
        )

        max_width = self._marquee_max_width()
        text_width = 0.0
        if needed:
            font = QFont("Segoe UI")
            font.setPixelSize(11)
            text_width = QFontMetrics(font).horizontalAdvance(title)

        distance = text_width - max_width
        if not needed or distance <= 0:
            self.marquee_timer.stop()
            self._marquee_elapsed = 0.0
            self._marquee_duration = 0.0
            return

        self._marquee_duration = max(4.0, 2.0 * (distance / 25.0 + 1.0))
        if not self.marquee_timer.isActive():
            self._marquee_elapsed = 0.0
            self.marquee_timer.start()

    def _on_marquee_tick(self) -> None:
        self._marquee_elapsed += self.MARQUEE_INTERVAL_MS / 1000
        if self._marquee_duration > 0:
            self._marquee_elapsed %= self._marquee_duration
        self.update()

    def _marquee_offset(self, distance: float) -> float:
        if distance <= 0 or self._marquee_duration <= 0:
            return 0.0
        phase = 2 * math.pi * (self._marquee_elapsed / self._marquee_duration)
        return distance * (0.5 - 0.5 * math.cos(phase))

    # ---- 番茄钟 ----
    def _on_pomo_capsule_tick(self, value: object) -> None:
        duration = self.pomo_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self.pomo_capsule.set_progress(_clamp01(settled))

    def _on_pomo_card_tick(self, value: object) -> None:
        duration = self.pomo_card_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self.pomo_card_p = self._pomo_card_from + (
            self._pomo_card_to - self._pomo_card_from
        ) * settled
        if self.pomo_card_p < 0.5:
            self._pomo_hover = None
        self.update()

    def _update_pomo_card_target(self) -> None:
        target = 1.0 if (self.expanded and self._pomo_card_open) else 0.0
        if (
            abs(self._pomo_card_to - target) < 0.001
            and self.pomo_card_animation.state() == QVariantAnimation.State.Running
        ):
            return
        self.pomo_card_animation.stop()
        self._pomo_card_from = self.pomo_card_p
        self._pomo_card_to = target
        self.pomo_card_animation.start()

    # ---- 番茄钟卡片布局 ----
    def _pomo_time_rect(self) -> QRectF:
        left = (float(self.width()) - self.POMODORO_TIME_W) / 2.0
        return QRectF(
            left,
            self.POMODORO_TIME_Y - self.POMODORO_TIME_H / 2.0,
            self.POMODORO_TIME_W,
            self.POMODORO_TIME_H,
        )

    def _pomo_preset_rects(self) -> list[tuple[int, QRectF]]:
        count = len(self.POMODORO_PRESETS)
        total = count * self.POMODORO_PRESET_W + (count - 1) * self.POMODORO_PRESET_GAP
        left = (float(self.width()) - total) / 2.0
        rects: list[tuple[int, QRectF]] = []
        for index, minutes in enumerate(self.POMODORO_PRESETS):
            x = left + index * (self.POMODORO_PRESET_W + self.POMODORO_PRESET_GAP)
            rects.append(
                (
                    minutes,
                    QRectF(
                        x,
                        self.POMODORO_PRESET_Y - self.POMODORO_CHIP_H / 2.0,
                        self.POMODORO_PRESET_W,
                        self.POMODORO_CHIP_H,
                    ),
                )
            )
        return rects

    def _pomo_tune_rects(self) -> list[tuple[int, str, QRectF]]:
        specs = (
            (self.POMODORO_TUNE_SMALL, "+5min"),
            (-self.POMODORO_TUNE_SMALL, "-5min"),
            (self.POMODORO_TUNE_BIG, "+0.5h"),
            (-self.POMODORO_TUNE_BIG, "-0.5h"),
        )
        count = len(specs)
        total = count * self.POMODORO_TUNE_W + (count - 1) * self.POMODORO_TUNE_GAP
        left = (float(self.width()) - total) / 2.0
        rects: list[tuple[int, str, QRectF]] = []
        for index, (delta, label) in enumerate(specs):
            x = left + index * (self.POMODORO_TUNE_W + self.POMODORO_TUNE_GAP)
            rects.append(
                (
                    delta,
                    label,
                    QRectF(
                        x,
                        self.POMODORO_TUNE_Y - self.POMODORO_CHIP_H / 2.0,
                        self.POMODORO_TUNE_W,
                        self.POMODORO_CHIP_H,
                    ),
                )
            )
        return rects

    def _pomo_button_rects(self) -> list[tuple[str, QRectF]]:
        total = (
            self.POMODORO_START_W + self.POMODORO_BUTTON_GAP + self.POMODORO_CANCEL_W
        )
        left = (float(self.width()) - total) / 2.0
        top = self.POMODORO_BUTTON_Y - self.POMODORO_BUTTON_H / 2.0
        return [
            (
                "start",
                QRectF(left, top, self.POMODORO_START_W, self.POMODORO_BUTTON_H),
            ),
            (
                "cancel",
                QRectF(
                    left + self.POMODORO_START_W + self.POMODORO_BUTTON_GAP,
                    top,
                    self.POMODORO_CANCEL_W,
                    self.POMODORO_BUTTON_H,
                ),
            ),
        ]

    def _pomo_control_at(self, pos: QPoint):
        if not (self.expanded and self._pomo_card_open):
            return None
        point = QPointF(pos)
        if self._pomo_time_rect().contains(point):
            return "time"
        for minutes, rect in self._pomo_preset_rects():
            if rect.contains(point):
                return f"preset:{minutes}"
        for delta, _label, rect in self._pomo_tune_rects():
            if rect.contains(point):
                return f"tune:{delta}"
        for key, rect in self._pomo_button_rects():
            if rect.contains(point):
                return key
        return None

    def _handle_pomo_click(self, pos: QPoint) -> None:
        """番茄钟卡片内的左键命中：单击与双击的第二次点击共用。"""
        self.auto_collapse_timer.stop()
        if self.pomo_edit.isVisible() and not self._pomo_time_rect().contains(
            QPointF(pos)
        ):
            self._commit_pomo_edit()
        key = self._pomo_control_at(pos)
        if key == "time":
            self._begin_pomo_edit()
        elif key == "start":
            self._start_pomodoro()
        elif key == "cancel":
            self._cancel_pomodoro()
        elif key and key.startswith("preset:"):
            if not self.pomo_running:
                self._set_pomo_seconds(int(key.split(":")[1]) * 60)
        elif key and key.startswith("tune:"):
            if not self.pomo_running:
                self._adjust_pomo_seconds(int(key.split(":")[1]))
        else:
            # 点击卡片空白：沿用主岛原有的收起逻辑
            self.toggle()

    # ---- 番茄钟时间换算 ----
    def _format_pomo_clock(self, seconds: float) -> str:
        total = max(0, int(round(seconds)))
        hours, rest = divmod(total, 3600)
        minutes, secs = divmod(rest, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"

    @staticmethod
    def _format_pomo_short(seconds: float) -> str:
        total = max(0, int(math.ceil(seconds)))
        minutes, secs = divmod(total, 60)
        return f"{minutes:02d}:{secs:02d}"

    def _pomo_display_seconds(self) -> int:
        if self.pomo_running:
            return max(0, int(math.ceil(self.pomo_remaining)))
        return self.pomo_seconds

    def _pomo_end_text(self) -> str:
        finish = datetime.now() + timedelta(seconds=self._pomo_display_seconds())
        return finish.strftime("%Y-%m-%d %H:%M")

    def _parse_pomo_text(self, text: str) -> int | None:
        raw = (text or "").strip().replace("：", ":")
        if not raw:
            return None
        if ":" in raw:
            parts = raw.split(":")
            if len(parts) > 3 or any(not part.isdigit() for part in parts):
                return None
            values = [int(part) for part in parts]
            if len(values) == 1:
                total = values[0] * 60
            elif len(values) == 2:
                total = values[0] * 60 + values[1]
            else:
                total = values[0] * 3600 + values[1] * 60 + values[2]
        else:
            if not raw.isdigit():
                return None
            if len(raw) <= 2:
                total = int(raw) * 60
            elif len(raw) <= 4:
                total = int(raw[:-2]) * 60 + int(raw[-2:])
            else:
                digits = raw[:6].rjust(6, "0")
                total = (
                    int(digits[:2]) * 3600
                    + int(digits[2:4]) * 60
                    + int(digits[4:6])
                )
        return int(_clamp(total, 0, self.POMODORO_MAX_SECONDS))

    def _set_pomo_seconds(self, seconds: float) -> None:
        value = int(_clamp(seconds, 0, self.POMODORO_MAX_SECONDS))
        if value == self.pomo_seconds:
            return
        self.pomo_seconds = value
        if self._pomo_card_open:
            self.update()

    def _adjust_pomo_seconds(self, delta: int) -> None:
        self._set_pomo_seconds(self.pomo_seconds + delta)

    def _on_pomo_wheel(self, event) -> bool:
        if not (self.expanded and self._pomo_card_open) or self.pomo_running:
            return False
        if not self._pomo_time_rect().contains(QPointF(event.position())):
            return False
        steps = int(event.angleDelta().y() / 120)
        if steps == 0:
            return False
        self._adjust_pomo_seconds(steps * 60)
        return True

    # ---- 番茄钟手动输入 ----
    def _begin_pomo_edit(self) -> None:
        if self.pomo_running:
            return
        self.auto_collapse_timer.stop()
        rect = self._pomo_time_rect().toRect().adjusted(2, 2, -2, -2)
        self.pomo_edit.setGeometry(rect)
        self.pomo_edit.setText(self._format_pomo_clock(self.pomo_seconds))
        self.pomo_edit.setVisible(True)
        self.pomo_edit.raise_()
        self.activateWindow()
        self.pomo_edit.setFocus()
        self.pomo_edit.selectAll()

    def _commit_pomo_edit(self) -> None:
        if not hasattr(self, "pomo_edit") or not self.pomo_edit.isVisible():
            return
        text = self.pomo_edit.text()
        self.pomo_edit.setVisible(False)
        parsed = self._parse_pomo_text(text)
        if parsed is not None:
            self._set_pomo_seconds(parsed)
        self.update()

    def _hide_pomo_edit(self) -> None:
        if hasattr(self, "pomo_edit"):
            self.pomo_edit.setVisible(False)

    # ---- 番茄钟运行 ----
    def _start_pomodoro(self) -> None:
        self._commit_pomo_edit()
        if self.pomo_running:
            self._show_pomodoro_tip("已有正在运行的番茄钟")
            return
        if self.pomo_seconds <= 0:
            return
        self.pomo_running = True
        self._pomo_total = self.pomo_seconds
        self.pomo_remaining = float(self.pomo_seconds)
        self._pomo_deadline = time.monotonic() + self.pomo_seconds
        self.pomo_capsule.set_remaining(self._format_pomo_short(self.pomo_remaining))
        self.pomo_capsule.set_progress(0.0)
        self.pomo_capsule.setVisible(True)
        self._sync_clip_windows()
        self.pomo_animation.stop()
        self.pomo_animation.start()
        self.pomo_timer.start()
        self._pomo_card_open = False
        self._pomo_hover = None
        self._hide_pomo_edit()
        self._update_pomo_card_target()
        self._update_card_target()
        if self.expanded:
            self.toggle()
        else:
            self._refresh_clip_layout_shift()
        self.update()

    def _on_pomodoro_tick(self) -> None:
        if not self.pomo_running:
            self.pomo_timer.stop()
            return
        remaining = self._pomo_deadline - time.monotonic()
        if remaining <= 0.0:
            self.pomo_remaining = 0.0
            self._finish_pomodoro()
            return
        self.pomo_remaining = remaining
        self.pomo_capsule.set_remaining(self._format_pomo_short(remaining))
        if self._pomo_card_open:
            self.update()

    def _teardown_pomodoro_capsule(self) -> None:
        self.pomo_animation.stop()
        self.pomo_capsule.set_progress(0.0)
        self.pomo_capsule.setVisible(False)
        if not self.expanded and (
            self.geometry_animation.state() != QVariantAnimation.State.Running
        ):
            # 胶囊消失后整组立即回中，避免剪贴胶囊先跳位再滑动
            target = self._target_geometry(self.width(), self.height())
            if target.x() != self.x():
                self.setGeometry(target)
        self._sync_clip_windows()

    def _finish_pomodoro(self) -> None:
        self.pomo_running = False
        self.pomo_timer.stop()
        self._teardown_pomodoro_capsule()
        if self._pomo_card_open:
            self._pomo_card_open = False
            self._hide_pomo_edit()
            self._update_pomo_card_target()
            if self.expanded:
                self.toggle()
        self._play_pomodoro_sound()
        minutes = max(1, int(round(self._pomo_total / 60.0)))
        self._show_pomodoro_popup(
            "专注完成", f"你已完成 {minutes} 分钟的专注", True, 0
        )

    def _cancel_pomodoro(self) -> None:
        self._hide_pomo_edit()
        if self.pomo_running:
            self.pomo_running = False
            self.pomo_timer.stop()
            self._teardown_pomodoro_capsule()
        if self._pomo_card_open:
            self._pomo_card_open = False
            self._update_pomo_card_target()
            if self.expanded:
                self.toggle()
        self.update()

    @staticmethod
    def _play_pomodoro_sound() -> None:
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            QApplication.beep()

    def _on_alt_double_tapped(self) -> None:
        """双击 Alt：提前结束正在运行的番茄钟，走完整结束流程。"""
        if self.pomo_running:
            self._finish_pomodoro()

    # ---- 番茄钟卡片显隐 ----
    def _open_pomodoro_card(self, from_capsule: bool = False) -> None:
        if self.pomo_running and not from_capsule:
            self._show_pomodoro_tip("已有正在运行的番茄钟")
            return
        self._pomo_card_open = True
        self._pomo_hover = None
        self.auto_collapse_timer.stop()
        if not self.expanded:
            self.toggle()
        else:
            self._update_pomo_card_target()
            self._update_card_target()
            self.update()
        self.raise_()

    def _close_pomodoro_card(self) -> None:
        self._hide_pomo_edit()
        self._pomo_hover = None
        self._pomo_card_open = False
        self._update_pomo_card_target()
        self._update_card_target()
        if self.expanded:
            self.toggle()

    def _toggle_pomodoro_card(self) -> None:
        if not self.pomo_running:
            return
        if self.expanded and self._pomo_card_open:
            self._close_pomodoro_card()
        else:
            self._open_pomodoro_card(from_capsule=True)

    # ---- 番茄钟提示 ----
    def _show_pomodoro_tip(self, message: str) -> None:
        self._show_pomodoro_popup("番茄钟", message, False, 2200)

    def _show_pomodoro_popup(
        self, title: str, message: str, button: bool, auto_ms: int
    ) -> None:
        area = self._screen_area()
        width = PomodoroPopup.WIDTH
        height = PomodoroPopup.HEIGHT
        x = int(round(area.x() + (area.width() - width) / 2.0))
        y = self.y() + self.height() + 12
        y = min(y, area.y() + area.height() - height - 10)
        self.pomo_popup.present(title, message, x, y, button, auto_ms)

    # ---- 右键菜单 ----
    def _show_context_menu(self, global_pos: QPoint) -> None:
        self._commit_pomo_edit()
        self.hover_expand_timer.stop()
        self.auto_collapse_timer.stop()
        self.outside_click_timer.stop()

        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background-color:#111114;border:1px solid rgba(255,255,255,30);"
            "border-radius:10px;padding:6px;}"
            "QMenu::item{color:#ffffff;padding:7px 22px;border-radius:6px;}"
            "QMenu::item:selected{background-color:rgba(74,158,255,70);}"
        )
        open_action = menu.addAction("开启番茄钟")
        close_action = None
        if self._pomo_card_open and self.expanded:
            close_action = menu.addAction("关闭番茄钟面板")

        chosen = menu.exec(global_pos)
        self._left_down = self._left_button_down()
        if chosen is open_action:
            self._open_pomodoro_card()
        elif close_action is not None and chosen is close_action:
            self._close_pomodoro_card()
        if self.expanded and not self._pomo_card_open:
            self.auto_collapse_timer.start()

    def _update_card_target(self) -> None:
        playing = bool(self.media and self.media.get("playing"))
        # 音乐卡片与番茄钟卡片互斥：番茄钟打开时媒体卡片必须收起
        target = 1.0 if (self.expanded and playing and not self._pomo_card_open) else 0.0
        if abs(self._card_to - target) < 0.001 and self.card_animation.state() == QVariantAnimation.State.Running:
            return
        self.card_animation.stop()
        self._card_from = self.card_p
        self._card_to = target
        self.card_animation.start()
        self._update_progress_timer()
        self._animate_width()

    def _on_card_tick(self, value: object) -> None:
        duration = self.card_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self.card_p = self._card_from + (self._card_to - self._card_from) * settled
        if self.card_p < 0.5:
            self._hover_btn = None
            self._btn_hover_p = 0.0
        self._update_progress_timer()
        self.update()

    def _card_active(self) -> bool:
        return bool(
            self.expanded
            and self.card_p > 0.5
            and self.media
            and self.media.get("playing")
        )

    def _update_progress_timer(self) -> None:
        if self._card_active():
            if not self.progress_timer.isActive():
                self.progress_timer.start()
        elif self.progress_timer.isActive():
            self.progress_timer.stop()

    def _current_position_ms(self) -> float:
        if self._seeking:
            return float(self._seek_ms)
        if not self.media:
            return 0.0
        position = float(self.media.get("position_ms") or 0)
        duration = float(self.media.get("duration_ms") or 0)
        if self.media.get("playing"):
            position += (time.monotonic() - self._media_stamp) * 1000
        if duration > 0:
            position = min(position, duration)
        return max(0.0, position)

    def _on_battery_updated(self, data: object) -> None:
        self.battery = data if isinstance(data, dict) else None
        self.update()

    def closeEvent(self, event) -> None:
        self.outside_click_timer.stop()
        try:
            QApplication.clipboard().dataChanged.disconnect(self._on_clipboard_changed)
        except (TypeError, RuntimeError):
            pass
        if hasattr(self, "clip_card"):
            self.clip_card.close()
        if hasattr(self, "clip_capsule"):
            self.clip_capsule.close()
        if hasattr(self, "clip_morph"):
            self.clip_morph.close()
        if hasattr(self, "clip_idle_timer"):
            self.clip_idle_timer.stop()
        if hasattr(self, "pomo_timer"):
            self.pomo_timer.stop()
        if hasattr(self, "pomo_animation"):
            self.pomo_animation.stop()
        if hasattr(self, "pomo_card_animation"):
            self.pomo_card_animation.stop()
        if hasattr(self, "pomo_popup"):
            self.pomo_popup.close()
        if hasattr(self, "pomo_capsule"):
            self.pomo_capsule.close()
        if hasattr(self, "alt_watcher"):
            self.alt_watcher.stop()
        self.battery_worker.stop()
        self.media_worker.stop()
        self.palette_worker.stop()
        super().closeEvent(event)

    @staticmethod
    def _left_button_down() -> bool:
        """读取系统左键状态（Win32 原生接口，不做全局钩子）。"""
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)

    def _poll_outside_click(self) -> None:
        down = self._left_button_down()
        pressed = down and not self._left_down
        self._left_down = down
        if not pressed or not self.expanded:
            return
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        # 外部点击：清除自动收起倒计时，立即弹性收起
        self.auto_collapse_timer.stop()
        # 展开是由胶囊点击触发、且紧随其后的第二次点击：视为双击，收起并居中
        if (
            self._expand_click_stamp
            and (time.monotonic() - self._expand_click_stamp) * 1000
            <= self._double_click_ms()
        ):
            self.anchor_x = None
        self.toggle()

    def _create_animations(self) -> None:
        self.geometry_animation = QPropertyAnimation(self, b"geometry", self)
        self.geometry_animation.setDuration(400)
        self.geometry_animation.finished.connect(self._on_geometry_finished)

        # 时间文字独立的弹簧进度动画（线性推进，曲线在 _on_hero_tick 中计算）
        self.hero_animation = QVariantAnimation(self)
        self.hero_animation.setStartValue(0.0)
        self.hero_animation.setEndValue(1.0)
        self.hero_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.hero_animation.valueChanged.connect(self._on_hero_tick)

        # 悬停电池时的横向拉伸弹簧动画
        self.extend_animation = QVariantAnimation(self)
        self.extend_animation.setStartValue(0.0)
        self.extend_animation.setEndValue(1.0)
        self.extend_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.extend_animation.setDuration(320)
        self.extend_animation.valueChanged.connect(self._on_extend_tick)

        # 时间卡片 ↔ 音乐卡片的弹性切换
        self.card_animation = QVariantAnimation(self)
        self.card_animation.setStartValue(0.0)
        self.card_animation.setEndValue(1.0)
        self.card_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.card_animation.setDuration(320)
        self.card_animation.valueChanged.connect(self._on_card_tick)

        # 切歌 / 封面更新的交叉淡入（统一弹簧质感）
        self.media_swap_animation = QVariantAnimation(self)
        self.media_swap_animation.setStartValue(0.0)
        self.media_swap_animation.setEndValue(1.0)
        self.media_swap_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.media_swap_animation.setDuration(320)
        self.media_swap_animation.valueChanged.connect(self._on_media_swap_tick)

        # 按钮 hover 的轻微弹性缩放
        self.btn_hover_animation = QVariantAnimation(self)
        self.btn_hover_animation.setStartValue(0.0)
        self.btn_hover_animation.setEndValue(1.0)
        self.btn_hover_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.btn_hover_animation.setDuration(150)
        self.btn_hover_animation.valueChanged.connect(self._on_btn_hover_tick)

        # 播放状态下的面板加宽
        self.width_animation = QVariantAnimation(self)
        self.width_animation.setStartValue(0.0)
        self.width_animation.setEndValue(1.0)
        self.width_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.width_animation.setDuration(320)
        self.width_animation.valueChanged.connect(self._on_width_tick)
        self._width_from = 0.0
        self._width_to = 0.0

        # 收起胶囊的播放态（歌名 + 加宽）
        self.pill_animation = QVariantAnimation(self)
        self.pill_animation.setStartValue(0.0)
        self.pill_animation.setEndValue(1.0)
        self.pill_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.pill_animation.setDuration(320)
        self.pill_animation.valueChanged.connect(self._on_pill_tick)

        # 播放模式整体过渡（时间文字位置/字号跟随，不随展开收起反弹）
        self.music_animation = QVariantAnimation(self)
        self.music_animation.setStartValue(0.0)
        self.music_animation.setEndValue(1.0)
        self.music_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.music_animation.setDuration(320)
        self.music_animation.valueChanged.connect(self._on_music_tick)

        # 按下胶囊的弹性放大回弹：60ms 放大 + 240ms 弹性归位
        self.pulse_animation = QVariantAnimation(self)
        self.pulse_animation.setStartValue(0.0)
        self.pulse_animation.setEndValue(1.0)
        self.pulse_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.pulse_animation.setDuration(self.PULSE_TOTAL_MS)
        self.pulse_animation.valueChanged.connect(self._on_pulse_tick)
        self.pulse_animation.finished.connect(self._on_pulse_finished)

        # 拖拽松手后的边缘吸附：允许轻微越过对齐线再回弹
        self.snap_animation = QVariantAnimation(self)
        self.snap_animation.setStartValue(0.0)
        self.snap_animation.setEndValue(1.0)
        self.snap_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.snap_animation.setDuration(self.SNAP_TOTAL_MS)
        self.snap_animation.valueChanged.connect(self._on_snap_tick)

        # 附属剪贴胶囊的弹出/收起（与主窗口同一弹簧质感）
        self.clip_animation = QVariantAnimation(self)
        self.clip_animation.setStartValue(0.0)
        self.clip_animation.setEndValue(1.0)
        self.clip_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.clip_animation.setDuration(320)
        self.clip_animation.valueChanged.connect(self._on_clip_tick)

        # 剪贴胶囊出现/消失时整组的水平重新居中
        self.clip_shift_animation = QVariantAnimation(self)
        self.clip_shift_animation.setStartValue(0.0)
        self.clip_shift_animation.setEndValue(1.0)
        self.clip_shift_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.clip_shift_animation.setDuration(340)
        self.clip_shift_animation.valueChanged.connect(self._on_clip_shift_tick)

        # 剪贴胶囊在完整形态与小圆之间弹性缩放
        self.clip_width_animation = QVariantAnimation(self)
        self.clip_width_animation.setStartValue(0.0)
        self.clip_width_animation.setEndValue(1.0)
        self.clip_width_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.clip_width_animation.setDuration(320)
        self.clip_width_animation.valueChanged.connect(self._on_clip_width_tick)

        # 主岛右侧剪贴指示器：剪刀图标 ↔ 小圆点的弹性形变
        self.clip_indicator_animation = QVariantAnimation(self)
        self.clip_indicator_animation.setStartValue(0.0)
        self.clip_indicator_animation.setEndValue(1.0)
        self.clip_indicator_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.clip_indicator_animation.setDuration(280)
        self.clip_indicator_animation.valueChanged.connect(self._on_indicator_tick)

        # 细胞分裂 / 合并：液态形变进度
        self.clip_morph_animation = QVariantAnimation(self)
        self.clip_morph_animation.setStartValue(0.0)
        self.clip_morph_animation.setEndValue(1.0)
        self.clip_morph_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.clip_morph_animation.setDuration(self.CLIP_SPLIT_MS)
        self.clip_morph_animation.valueChanged.connect(self._on_clip_morph_tick)
        self.clip_morph_animation.finished.connect(self._on_clip_morph_finished)

        # 番茄钟胶囊弹出：与剪贴胶囊同款弹簧缩放
        self.pomo_animation = QVariantAnimation(self)
        self.pomo_animation.setStartValue(0.0)
        self.pomo_animation.setEndValue(1.0)
        self.pomo_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.pomo_animation.setDuration(320)
        self.pomo_animation.valueChanged.connect(self._on_pomo_capsule_tick)

        # 番茄钟卡片与其他展开卡片的弹性切换（与媒体卡片完全互斥）
        self.pomo_card_animation = QVariantAnimation(self)
        self.pomo_card_animation.setStartValue(0.0)
        self.pomo_card_animation.setEndValue(1.0)
        self.pomo_card_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.pomo_card_animation.setDuration(320)
        self.pomo_card_animation.valueChanged.connect(self._on_pomo_card_tick)

    @staticmethod
    def _spring(time_s: float) -> float:
        """阻尼弹簧阶跃响应，返回 0→1 的位移比例（含轻微过冲）。"""
        if time_s <= 0.0:
            return 0.0
        zeta = IslandWindow.SPRING_ZETA
        omega = IslandWindow.SPRING_OMEGA
        omega_d = omega * math.sqrt(1.0 - zeta * zeta)
        decay = math.exp(-zeta * omega * time_s)
        return 1.0 - decay * (
            math.cos(omega_d * time_s) + (zeta * omega / omega_d) * math.sin(omega_d * time_s)
        )

    def _on_hero_tick(self, value: object) -> None:
        elapsed = float(value) * self._hero_duration
        settled = self._spring(elapsed) / self._spring(self._hero_duration)
        self.spring_p = self._hero_from + (self._hero_to - self._hero_from) * settled
        self.update()

    def _start_hero_animation(self, target: float) -> None:
        self.hero_animation.stop()
        self._hero_from = self.spring_p
        self._hero_to = target
        self._hero_duration = 0.4 if target > 0.5 else 0.3
        self.hero_animation.setDuration(int(self._hero_duration * 1000))
        self.hero_animation.start()

    def _on_extend_tick(self, value: object) -> None:
        duration = self.extend_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self.extend_p = self._extend_from + (self._extend_to - self._extend_from) * settled
        self._apply_extension_geometry()

    def _on_btn_hover_tick(self, value: object) -> None:
        duration = self.btn_hover_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        self._btn_hover_p = self._btn_hover_from + (
            self._btn_hover_to - self._btn_hover_from
        ) * settled
        self.update()

    def _set_hover_button(self, kind: object) -> None:
        if kind == self._hover_btn:
            return
        self._hover_btn = kind
        self.btn_hover_animation.stop()
        self._btn_hover_from = self._btn_hover_p
        self._btn_hover_to = 1.0 if kind else 0.0
        self.btn_hover_animation.start()

    def _collapsed_base_width(self) -> int:
        return (
            self.COLLAPSED_WIDE_WIDTH
            if self._has_song_info()
            else self.COLLAPSED_SIZE[0]
        )

    def _base_width_target(self) -> int:
        return self.EXPANDED_SIZE[0] if self.expanded else self._collapsed_base_width()

    def _on_width_tick(self, value: object) -> None:
        duration = self.width_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._spring(elapsed) / self._spring(duration)
        width = self._width_from + (self._width_to - self._width_from) * settled
        if self.geometry_animation.state() == QVariantAnimation.State.Running:
            return
        if self._extension_active():
            return
        height = self.EXPANDED_SIZE[1] if self.expanded else self.COLLAPSED_SIZE[1]
        geometry = self._target_geometry(int(round(width)), height)
        if geometry != self.geometry():
            self.setGeometry(geometry)

    def _animate_width(self) -> None:
        if self.geometry_animation.state() == QVariantAnimation.State.Running:
            return
        # 拉伸展示电量期间不允许基础宽度动画把胶囊缩回去
        if self._extension_active():
            return
        target = float(self._base_width_target())
        if abs(self.width() - target) < 0.5:
            return
        self.width_animation.stop()
        self._width_from = float(self.width())
        self._width_to = target
        self.width_animation.start()

    def _apply_extension_geometry(self) -> None:
        if self.expanded:
            return
        p = _clamp01(self.extend_p)
        base = self._collapsed_base_width()
        extra = self.EXTENDED_WIDTH - self.COLLAPSED_SIZE[0]
        width = int(round(base + extra * p))
        if width == self.width():
            self.update()
            return
        # 以收起态基准（含播放加宽）为锚点伸展：默认向右，靠右放不下时改为向左
        left = self._collapsed_x()
        if self._extension_grows_left():
            base_width = self._collapsed_base_width()
            left = left + base_width - width
            area = self._screen_area()
            left = max(left, area.x() + self.EDGE_MARGIN)
        self.setGeometry(left, self.y(), width, self.COLLAPSED_SIZE[1])

    def _collapsed_x(self) -> int:
        """收起态基准左边缘：按当前基础宽度（200 / 320）计算。"""
        return self._collapsed_left()

    def _extension_active(self) -> bool:
        """收起态是否处于（或即将进入）横向拉伸展示电量的状态。"""
        return bool(
            not self.expanded
            and (self.extend_p > 0.001 or self._extend_to > 0.001)
        )

    def _set_extension(self, extended: bool) -> None:
        if self.expanded:
            return
        target = 1.0 if extended else 0.0
        if abs(self._extend_to - target) < 0.001 and self.extend_animation.state() == QVariantAnimation.State.Running:
            return
        self.extend_animation.stop()
        self._extend_from = self.extend_p
        self._extend_to = target
        if target > 0.5:
            # 拉伸优先，停掉可能在跑的基础宽度动画
            self.width_animation.stop()
        self.extend_animation.start()

    def _hover_expand(self) -> None:
        if self.expanded or self._pomo_card_open:
            return
        # 触发前按真实光标位置复核，避免进入事件取到滞后坐标
        pos = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(pos):
            return
        # 悬停在附属剪贴胶囊上时，禁止触发展开
        if self.clip_capsule.isVisible() and self.clip_capsule.geometry().contains(
            QCursor.pos()
        ):
            return
        # 悬停主岛右侧剪贴指示器时同样不展开
        if self._clip_indicator_hit(pos):
            return
        if self._ring_hit(pos):
            return
        if self.extend_p > 0.35 and self._in_detail_zone(pos.x()):
            return
        self._set_extension(False)
        self.toggle()

    def _extension_grows_left(self) -> bool:
        """右侧空间不足时，拉伸改为向左伸展，保证电量详情始终可见。"""
        if self.expanded:
            return False
        area = self._screen_area()
        base_width = self._collapsed_base_width()
        base_x = self._target_geometry(base_width, self.COLLAPSED_SIZE[1]).x()
        max_width = base_width + (self.EXTENDED_WIDTH - self.COLLAPSED_SIZE[0])
        return base_x + max_width > area.x() + area.width() - self.EDGE_MARGIN

    def _detail_zone(self) -> tuple[float, float]:
        """拉伸后电量详情文字所在的横向区间（在圆环的另一侧）。"""
        ring = self._collapsed_ring_center_x()
        gap = self.COLLAPSED_RING_SIZE / 2 + 2
        if self._extension_grows_left():
            # 左侧伸展时避开中间歌名，详情紧贴圆环左侧
            song_right = (self.width() + self._marquee_max_width()) / 2 + 8
            return min(song_right, ring - gap), ring - gap
        return ring + gap, float(self.width()) - 12.0

    def _in_detail_zone(self, x: float) -> bool:
        left, right = self._detail_zone()
        return left <= x <= right

    def _collapsed_center_x(self) -> float:
        """收起态主胶囊自身的水平中心：左侧胶囊占宽时整体向右让位，保证整组居中。"""
        area = self._screen_area()
        return area.x() + area.width() / 2 + self._clip_extra() / 2

    def _collapsed_min_left(self) -> float:
        """收起态左边界：有剪贴胶囊时为其预留位置，避免整组越出屏幕。"""
        area = self._screen_area()
        return float(area.x() + self.EDGE_MARGIN) + self._clip_extra()

    def _collapsed_left(self) -> int:
        """收起胶囊的左边缘（停靠过则用停靠位置，否则整组居中）。"""
        area = self._screen_area()
        margin = self.EDGE_MARGIN
        width = self._collapsed_base_width()
        if self.anchor_x is None:
            return self._target_geometry(width, self.COLLAPSED_SIZE[1]).x()
        return int(
            round(
                _clamp(
                    self.anchor_x,
                    self._collapsed_min_left(),
                    area.x() + area.width() - width - margin,
                )
            )
        )

    def _expanded_left(self) -> int:
        """展开面板的左边缘：水平中心对齐收起胶囊，并保证不出屏。"""
        area = self._screen_area()
        margin = self.EDGE_MARGIN
        width = self.EXPANDED_SIZE[0]
        if self.anchor_x is None:
            center = area.x() + area.width() / 2
            return int(
                round(
                    _clamp(
                        center - width / 2,
                        area.x() + margin,
                        area.x() + area.width() - width - margin,
                    )
                )
            )
        center = self.anchor_x + self._collapsed_base_width() / 2
        return int(
            round(
                _clamp(
                    center - width / 2,
                    area.x() + margin,
                    area.x() + area.width() - width - margin,
                )
            )
        )

    def _target_geometry(self, width: int, height: int) -> QRect:
        area = self._screen_area()
        margin = self.EDGE_MARGIN
        if self.expanded:
            return QRect(self._expanded_left(), area.y() + margin, width, height)
        if self.anchor_x is not None:
            # 用户拖动过的位置：保持左边缘，留出与上边距一致的边距
            left = int(
                round(
                    _clamp(
                        self.anchor_x,
                        self._collapsed_min_left(),
                        area.x() + area.width() - width - margin,
                    )
                )
            )
            return QRect(left, area.y() + margin, width, height)
        # 居中：左侧番茄钟/剪贴胶囊占宽时整体右移，同时防止胶囊被挤出屏幕
        left = self._collapsed_center_x() - width / 2.0
        left = max(left, float(area.x() + margin) + self._clip_extra())
        left = min(left, float(area.x() + area.width() - width - margin))
        return QRect(int(round(left)), area.y() + margin, width, height)

    def _screen_area(self) -> QRect:
        screen = self.screen() or QApplication.primaryScreen()
        return screen.geometry()

    def toggle(self) -> None:
        expanding = not self.expanded
        self.expanded = expanding
        self.geometry_animation.stop()
        self.width_animation.stop()
        self.hover_expand_timer.stop()
        self._reset_clip_idle()

        if self.expanded:
            # 展开时立即结束横向拉伸，避免与面板动画互相拉扯
            self.extend_animation.stop()
            self.extend_p = 0.0
            self._extend_to = 0.0
            # 展开时收起剪贴胶囊与历史卡片
            self._update_clip_target()
            # 记录当前按键状态，避免把展开用的这次点击当成外部点击
            self._left_down = self._left_button_down()
            self.outside_click_timer.start()
        else:
            self.outside_click_timer.stop()
            self._pomo_card_open = False
            self._pomo_hover = None
            self._hide_pomo_edit()
            self._update_clip_target()

        target_size = (
            (self.EXPANDED_SIZE[0], self.EXPANDED_SIZE[1])
            if self.expanded
            else (self._collapsed_base_width(), self.COLLAPSED_SIZE[1])
        )
        self.geometry_animation.setStartValue(self.geometry())
        self.geometry_animation.setEndValue(self._target_geometry(*target_size))
        self.geometry_animation.setDuration(400 if self.expanded else 300)
        self.geometry_animation.setEasingCurve(
            QEasingCurve.Type.OutBack if self.expanded else QEasingCurve.Type.OutCubic
        )
        self.geometry_animation.start()

        self._start_hero_animation(1.0 if self.expanded else 0.0)
        self._update_card_target()
        self._update_pomo_card_target()
        self._update_pill_target()
        self._update_music_target()
        self._update_marquee()

    def update_time(self) -> None:
        now = datetime.now()
        weekday = "一二三四五六日"[now.weekday()]
        self.time_short = now.strftime("%H:%M")
        self.time_full = now.strftime("%H:%M:%S")
        self.date_text = f"{now.year}年{now.month}月{now.day}日  星期{weekday}"
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self._pomo_card_open and self.expanded:
                self._handle_pomo_click(pos)
                event.accept()
                return
            if self._card_active():
                button = self._media_button_at(pos)
                if button:
                    self.auto_collapse_timer.stop()
                    self._trigger_media_button(button)
                    event.accept()
                    return
                if self._progress_hit(pos):
                    self.auto_collapse_timer.stop()
                    self._seeking = True
                    self._seek_ms = self._seek_target_ms(pos.x())
                    self.update()
                    event.accept()
                    return
            if not self.expanded:
                # 收起态：按下先播放按压反馈，移动超过阈值才算拖拽
                self._begin_press(event.globalPosition().toPoint())
                event.accept()
                return
            # 面板内点击：重新计时，避免交互过程中被自动收起
            self.auto_collapse_timer.stop()
            self.toggle()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._seeking:
            self._seeking = False
            self.media_worker.request_seek(self._seek_ms)
            self._media_stamp = time.monotonic()
            self.update()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag_pending:
            was_dragging = self._dragging
            self._finish_press()
            if not was_dragging:
                # 停靠过位置时留出双击判定窗口，居中状态下单击立即展开
                if self.anchor_x is not None:
                    self.click_timer.start()
                else:
                    self._click_expand()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._pomo_card_open and self.expanded:
                # 卡片内双击：等同于再点一次控件（如 +5min 加两次），不收起卡片
                self._handle_pomo_click(event.position().toPoint())
            elif not self.expanded:
                # 双击：取消待执行的单击展开，直接弹性回到屏幕居中
                self.click_timer.stop()
                self._drag_pending = False
                self._dragging = False
                self._press_geom = None
                self._center_hint = False
                self._recenter()
            else:
                # 慢速双击已先触发展开：收起并回到屏幕居中
                self.auto_collapse_timer.stop()
                self.anchor_x = None
                self.toggle()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _click_expand(self) -> None:
        """单击胶囊展开，记录时间用于识别紧接着的双击。"""
        if self.expanded:
            return
        self._expand_click_stamp = time.monotonic()
        self.toggle()

    @staticmethod
    def _double_click_ms() -> int:
        hints = QApplication.styleHints()
        interval = int(hints.mouseDoubleClickInterval()) if hints else 0
        return interval if interval > 0 else 400

    def _trigger_media_button(self, kind: str) -> None:
        if kind == "play":
            self.media_worker.request_toggle_play()
        elif kind == "next":
            self.media_worker.request_skip_next()
        elif kind == "prev":
            self.media_worker.request_skip_previous()

    # ---- 收起态拖拽 ----
    SNAP_VELOCITY = 900.0
    DRAG_THRESHOLD = 4
    EDGE_MARGIN = 10
    CENTER_MAGNET = 26.0

    # 按压反馈：60ms 放大到峰值，再 240ms 弹性归位（阻尼小、过冲明显）
    PULSE_TOTAL_MS = 300
    PULSE_RISE_S = 0.06
    PULSE_SCALE = 1.10
    PULSE_ZETA = 0.45
    PULSE_OMEGA = 28.0

    # 松手吸附：弹性更大，允许越过对齐线约 10px 再回弹，280ms 内收敛
    SNAP_TOTAL_MS = 280
    SNAP_ZETA = 0.62
    SNAP_OMEGA = 22.0

    def _begin_press(self, global_pos: QPoint) -> None:
        self._drag_pending = True
        self._dragging = False
        self._press_global = global_pos
        self._press_geom = self.geometry()
        self._drag_vx = 0.0
        self._drag_last_x = float(global_pos.x())
        self._drag_last_t = time.monotonic()
        self._center_hint = False
        # 拖拽期间屏蔽悬停逻辑
        self.hover_expand_timer.stop()
        self._hover_zone = "none"
        self._set_extension(False)
        self.geometry_animation.stop()
        self.width_animation.stop()
        self.snap_animation.stop()
        self.pulse_animation.stop()
        self.pulse_animation.start()

    def _on_pulse_tick(self, value: object) -> None:
        if self._dragging or self._press_geom is None:
            return
        t = _clamp01(float(value)) * (self.pulse_animation.duration() / 1000)
        peak = self.PULSE_SCALE - 1.0
        if t <= self.PULSE_RISE_S:
            # 前 60ms 快速放大：先快后慢
            u = t / self.PULSE_RISE_S
            scale = 1.0 + peak * (1.0 - (1.0 - u) ** 3)
        else:
            # 后续弹性归位：阻尼弹簧，过冲明显且很快收敛
            tau = t - self.PULSE_RISE_S
            zeta = self.PULSE_ZETA
            omega = self.PULSE_OMEGA
            omega_d = omega * math.sqrt(1.0 - zeta * zeta)
            decay = math.exp(-zeta * omega * tau)
            scale = 1.0 + peak * decay * math.cos(omega_d * tau)

        base = self._press_geom
        width = max(1, int(round(base.width() * scale)))
        height = max(1, int(round(base.height() * scale)))
        self.setGeometry(
            int(round(base.x() + (base.width() - width) / 2)),
            int(round(base.y() + (base.height() - height) / 2)),
            width,
            height,
        )

    def _on_pulse_finished(self) -> None:
        if not self._dragging and self._press_geom is not None:
            self.setGeometry(self._press_geom)

    def _update_drag(self, global_pos: QPoint) -> None:
        if not self._drag_pending or self._press_geom is None:
            return

        if not self._dragging:
            if abs(global_pos.x() - self._press_global.x()) < self.DRAG_THRESHOLD:
                return
            self._dragging = True
            self.pulse_animation.stop()
            self.setGeometry(self._press_geom)
            self._drag_last_x = float(global_pos.x())
            self._drag_last_t = time.monotonic()
            self._drag_vx = 0.0
            return

        area = self._screen_area()
        width = self._press_geom.width()
        left_edge = self._collapsed_min_left()
        right_edge = float(area.x() + area.width() - width - self.EDGE_MARGIN)
        target_x = self._press_geom.x() + (global_pos.x() - self._press_global.x())
        target_x = _clamp(float(target_x), left_edge, right_edge)

        # 靠近整组居中位置时磁吸，并显示线框提示
        center_left = self._collapsed_center_x() - width / 2.0
        hint = abs(target_x - center_left) <= self.CENTER_MAGNET
        if hint:
            target_x = center_left
        if hint != self._center_hint:
            self._center_hint = hint
            self.update()

        # 垂直坐标保持不变
        if int(round(target_x)) != self.x():
            self.setGeometry(int(round(target_x)), self._press_geom.y(), width, self.height())

        now = time.monotonic()
        dt = now - self._drag_last_t
        if dt > 0.001:
            instant = (global_pos.x() - self._drag_last_x) / dt
            self._drag_vx = self._drag_vx * 0.55 + instant * 0.45
        self._drag_last_x = float(global_pos.x())
        self._drag_last_t = now

    def _finish_press(self) -> None:
        self._drag_pending = False
        self._center_hint = False
        self.pulse_animation.stop()

        if not self._dragging:
            if self._press_geom is not None:
                self.setGeometry(self._press_geom)
            self._press_geom = None
            self.update()
            return

        self._dragging = False
        area = self._screen_area()
        width = self.width()
        left_edge = self._collapsed_min_left()
        right_edge = float(area.x() + area.width() - width - self.EDGE_MARGIN)
        center_left = self._collapsed_center_x() - width / 2.0

        if abs(self._drag_vx) >= self.SNAP_VELOCITY:
            target = left_edge if self._drag_vx < 0 else right_edge
        else:
            target = float(self.x())

        target = _clamp(target, left_edge, right_edge)
        # 停在居中位置：回到"未停靠"状态，后续宽度变化继续以整组居中为准
        if abs(target - center_left) < 1.0:
            self.anchor_x = None
            target = center_left
        else:
            self.anchor_x = target

        self._snap_from = float(self.x())
        self._snap_to = target
        self._press_geom = None
        self.update()
        if abs(self._snap_from - self._snap_to) >= 0.5:
            self.snap_animation.stop()
            self.snap_animation.start()
        self._resume_hover_after_drag()

    def _recenter(self) -> None:
        """双击收起态胶囊：从当前位置弹性回到屏幕水平居中。"""
        if self.expanded:
            return
        width = self.width()
        center_x = self._collapsed_center_x()
        self.anchor_x = None
        self._snap_from = float(self.x())
        self._snap_to = center_x - width / 2
        if abs(self._snap_from - self._snap_to) >= 0.5:
            self.snap_animation.stop()
            self.snap_animation.start()

    @staticmethod
    def _snap_spring(time_s: float) -> float:
        """吸附用的低阻尼弹簧阶跃响应，带回弹。"""
        if time_s <= 0.0:
            return 0.0
        zeta = IslandWindow.SNAP_ZETA
        omega = IslandWindow.SNAP_OMEGA
        omega_d = omega * math.sqrt(1.0 - zeta * zeta)
        decay = math.exp(-zeta * omega * time_s)
        return 1.0 - decay * (
            math.cos(omega_d * time_s) + (zeta * omega / omega_d) * math.sin(omega_d * time_s)
        )

    def _on_snap_tick(self, value: object) -> None:
        duration = self.snap_animation.duration() / 1000
        elapsed = float(value) * duration
        settled = self._snap_spring(elapsed) / self._snap_spring(duration)
        x = self._snap_from + (self._snap_to - self._snap_from) * settled
        area = self._screen_area()
        left_edge = self._collapsed_min_left()
        right_edge = float(area.x() + area.width() - self.width() - self.EDGE_MARGIN)
        # 允许越过对齐线一小段（最多贴到屏幕边缘），再回弹归位
        x = _clamp(x, left_edge - self.EDGE_MARGIN, right_edge + self.EDGE_MARGIN)
        if int(round(x)) != self.x():
            self.setGeometry(int(round(x)), self.y(), self.width(), self.height())

    def _resume_hover_after_drag(self) -> None:
        pos = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(pos):
            self._hover_zone = "none"
            return
        if self._clip_indicator_hit(pos):
            self._hover_zone = "clip"
            self.hover_expand_timer.stop()
            self._set_extension(False)
            self._reset_clip_idle()
            if self.clip_stage == "dot":
                self._set_clip_stage("icon")
            self._show_clip_card(float(self.x()))
        elif self._ring_hit(pos):
            self._hover_zone = "ring"
            self._set_extension(True)
        else:
            self._hover_zone = "blank"
            self.hover_expand_timer.start()

    # ---- 音乐卡片横向布局几何 ----
    def _media_cover_rect(self) -> QRectF:
        """专辑封面区域：卡片左侧的圆角横向矩形。"""
        return QRectF(
            self.MEDIA_COVER_X,
            self.MEDIA_COVER_Y,
            self.MEDIA_COVER_W,
            self.MEDIA_COVER_H,
        )

    def _media_button_positions(self) -> list[tuple[str, float, float]]:
        """控制行：上一曲 / 播放暂停 / 下一曲，在卡片内水平居中排布。"""
        center = float(self.width()) / 2.0
        y = self.MEDIA_BUTTON_Y
        return [
            (kind, center + (index - 1) * self.MEDIA_BUTTON_GAP, y)
            for index, kind in enumerate(("prev", "play", "next"))
        ]

    def _media_info_rect(self) -> QRectF:
        """封面右侧区域：歌名 / 歌手。"""
        left = self.MEDIA_COVER_X + self.MEDIA_COVER_W + self.MEDIA_INFO_GAP
        right = float(self.width()) - self.MEDIA_CARD_PADDING
        return QRectF(left, 0.0, max(120.0, right - left), self.height() - 8.0)

    def _media_progress_rect(self) -> QRectF:
        """进度条：横跨卡片，左右两端留出当前时间 / 总时长的文字宽度。"""
        font = QFont("Segoe UI")
        font.setPixelSize(int(self.MEDIA_PROGRESS_TIME_FONT))
        label = max(float(QFontMetrics(font).horizontalAdvance("00:00")) + 12.0, 52.0)
        left = self.MEDIA_CARD_PADDING + label
        width = max(40.0, float(self.width()) - (self.MEDIA_CARD_PADDING + label) * 2)
        return QRectF(
            left,
            self.MEDIA_BAR_Y - self.MEDIA_BAR_H / 2.0,
            width,
            self.MEDIA_BAR_H,
        )

    def _media_button_at(self, pos: QPoint):
        if not self._card_active():
            return None
        for kind, x, y in self._media_button_positions():
            if (pos.x() - x) ** 2 + (pos.y() - y) ** 2 <= 15 ** 2:
                return kind
        return None

    def _progress_hit(self, pos: QPoint) -> bool:
        if not self._card_active():
            return False
        bar = self._media_progress_rect()
        return (
            bar.left() - 6 <= pos.x() <= bar.right() + 6
            and abs(pos.y() - self.MEDIA_BAR_Y) <= 9
        )

    def _seek_target_ms(self, x: float) -> int:
        bar = self._media_progress_rect()
        ratio = _clamp01((x - bar.left()) / bar.width())
        duration = float(self.media.get("duration_ms") or 0) if self.media else 0
        return int(duration * ratio)

    def _collapsed_ring_center_x(self) -> float:
        """收起态圆环位置：跟随加宽后的基础宽度，拉伸时保持不动。"""
        base = self.COLLAPSED_SIZE[0] + (
            self.COLLAPSED_WIDE_WIDTH - self.COLLAPSED_SIZE[0]
        ) * _clamp01(self.pill_p)
        if not self.expanded and self._extension_grows_left():
            # 向左伸展时圆环贴住固定不动的右边缘
            return (
                float(self.width())
                - self.COLLAPSED_RING_MARGIN
                - self.COLLAPSED_RING_SIZE / 2
            )
        anchor = min(float(self.width()), base)
        return anchor - self.COLLAPSED_RING_MARGIN - self.COLLAPSED_RING_SIZE / 2

    def _ring_hit(self, pos: QPoint) -> bool:
        if not self.battery:
            return False
        center_x = self._collapsed_ring_center_x()
        center_y = self.height() / 2
        radius = self.COLLAPSED_RING_SIZE / 2 + 4
        return (pos.x() - center_x) ** 2 + (pos.y() - center_y) ** 2 <= radius ** 2

    def _update_hover_zone(self, pos: QPoint) -> None:
        if self.expanded:
            return

        if self._clip_indicator_hit(pos):
            zone = "clip"
        elif self._ring_hit(pos):
            zone = "ring"
        elif self.extend_p > 0.35 and self._in_detail_zone(pos.x()):
            zone = "detail"
        else:
            zone = "blank"

        if zone == self._hover_zone:
            return
        if self._hover_zone == "clip" and zone != "clip":
            if not self.clip_card.is_dragging():
                self.clip_hide_timer.start()
        self._hover_zone = zone

        if zone == "clip":
            self.hover_expand_timer.stop()
            self._set_extension(False)
            self._reset_clip_idle()
            if self.clip_stage == "dot":
                self._set_clip_stage("icon")
            self._show_clip_card(float(self.x()))
        elif zone == "ring":
            self.hover_expand_timer.stop()
            self._set_extension(True)
        elif zone == "detail":
            self.hover_expand_timer.stop()
        else:
            self._set_extension(False)
            self.hover_expand_timer.start()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pending:
            self._update_drag(event.globalPosition().toPoint())
            event.accept()
            return

        pos = event.position().toPoint()

        if self._seeking:
            self._seek_ms = self._seek_target_ms(pos.x())
            self.update()
            return

        if self._pomo_card_open and self.expanded:
            self._set_hover_button(None)
            self._bar_hover = False
            hover = self._pomo_control_at(pos)
            if hover != self._pomo_hover:
                self._pomo_hover = hover
                self.update()
            super().mouseMoveEvent(event)
            return

        if self._card_active():
            self._set_hover_button(self._media_button_at(pos))
            self._bar_hover = self._progress_hit(pos)
        else:
            self._set_hover_button(None)
            self._bar_hover = False
            self._update_hover_zone(pos)

        super().mouseMoveEvent(event)

    def wheelEvent(self, event) -> None:
        # 时间输入框区域优先响应滚轮，避免触发其他悬浮交互
        if self._on_pomo_wheel(event):
            event.accept()
            return
        super().wheelEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "pomo_edit", None) and event.type() == QEvent.Type.Wheel:
            if not self.pomo_running:
                steps = int(event.angleDelta().y() / 120)
                if steps:
                    self._adjust_pomo_seconds(steps * 60)
            return True
        return super().eventFilter(obj, event)

    def enterEvent(self, event) -> None:
        self.auto_collapse_timer.stop()
        if not self.expanded:
            self._update_hover_zone(event.position().toPoint())
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._drag_pending:
            # 拖拽中光标离开窗口是正常现象，不做收起/拉伸处理
            super().leaveEvent(event)
            return
        if self._hover_zone == "clip" and not self.clip_card.is_dragging():
            self.clip_hide_timer.start()
        self._hover_zone = "none"
        self.hover_expand_timer.stop()
        self._set_hover_button(None)
        self._bar_hover = False
        if self.expanded:
            if not self._pomo_card_open:
                self.auto_collapse_timer.start()
        else:
            self._set_extension(False)
        super().leaveEvent(event)

    def _auto_collapse(self) -> None:
        if not self.expanded:
            return
        # 番茄钟卡片打开时不自动收起，避免设置时间时被打断
        if self._pomo_card_open:
            return
        # 鼠标仍在面板内（例如窗口刚收缩）时不收起
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        self.toggle()

    def moveEvent(self, event) -> None:
        self._sync_clip_windows()
        super().moveEvent(event)

    def resizeEvent(self, event) -> None:
        if hasattr(self, "pomo_edit") and self.pomo_edit.isVisible():
            self.pomo_edit.setGeometry(
                self._pomo_time_rect().toRect().adjusted(2, 2, -2, -2)
            )
        self.update()
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        radius = min(24.0, rect.height() / 2)

        painter.setBrush(QColor(0, 0, 0))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.drawRoundedRect(rect, radius, radius)

        p = max(0.0, self.spring_p)
        card = _clamp01(self.card_p)
        pomo = _clamp01(self.pomo_card_p)
        fade = 1.0 - pomo
        self._paint_media_glow(painter, card * fade)
        # 卡片态的时间改在控制行左侧显示，这里只在非卡片态绘制时间
        hero_y = self._paint_hero_time(painter, p, (1.0 - card) * fade)
        self._paint_date(painter, p, hero_y, (1.0 - card) * fade)
        pill_alpha = _clamp01(self.pill_p)
        self._paint_pill_song(painter, pill_alpha)
        self._paint_pill_cover(painter, pill_alpha)
        self._paint_volume_wave(painter, pill_alpha)
        self._paint_media_card(painter, card * fade)
        self._paint_pomodoro_card(painter, pomo)
        self._paint_extension(painter)
        self._paint_batteries(painter, p)
        self._paint_clip_indicator(painter, p)
        self._paint_center_hint(painter)

    def _paint_clip_indicator(self, painter: QPainter, p: float) -> None:
        """主岛右侧的剪贴指示器：蓝色剪刀图标 ↔ 蓝色小圆点。"""
        if self.clip_stage not in ("icon", "dot"):
            return
        if self._clip_morph_kind == "merge":
            return
        alpha = _clamp01(1.0 - p / 0.25)
        if alpha <= 0.01:
            return

        center_x = self._clip_indicator_center_x()
        center_y = self.height() / 2.0
        icon_p = _clamp01(self.clip_indicator_p)

        if icon_p > 0.02:
            scale = 0.55 + 0.45 * icon_p
            _draw_scissors(
                painter,
                center_x,
                center_y,
                13.0 * scale,
                _faded(CLIP_BLUE, alpha * icon_p),
            )
        if icon_p < 0.98:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_faded(CLIP_BLUE, alpha * (1.0 - icon_p)))
            painter.drawEllipse(QPointF(center_x, center_y), 3.4, 3.4)

    def _paint_center_hint(self, painter: QPainter) -> None:
        """拖拽到屏幕居中位置附近时的虚线吸附提示。"""
        if not self._center_hint or self.expanded:
            return
        inset = 3.5
        rect = QRectF(
            inset,
            inset,
            self.width() - inset * 2,
            self.height() - inset * 2,
        )
        if rect.width() <= 2 or rect.height() <= 2:
            return
        radius = max(2.0, rect.height() / 2)
        pen = QPen(QColor(255, 255, 255, 130), 1.0)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setDashPattern([3.0, 2.5])
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, radius, radius)
        painter.restore()

    def _paint_media_glow(self, painter: QPainter, alpha: float) -> None:
        """音乐卡片底部极轻的冷蓝色反光，随卡片淡入淡出。"""
        if alpha <= 0.02 or not self.expanded:
            return

        width = float(self.width())
        height = float(self.height())
        radius = 18.0

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.0, 0.0, width, height), radius, radius)

        painter.save()
        painter.setClipPath(clip)
        painter.setPen(Qt.PenStyle.NoPen)
        # 压扁的径向渐变：贴着底边的一层扁平光晕
        painter.translate(0.0, height)
        painter.scale(1.0, 0.2)

        spread = width * 0.62
        gradient = QRadialGradient(QPointF(width / 2, 0.0), spread)
        center = QColor(110, 176, 255)
        center.setAlphaF(0.78 * alpha)
        middle = QColor(110, 176, 255)
        middle.setAlphaF(0.34 * alpha)
        tail = QColor(110, 176, 255)
        tail.setAlphaF(0.10 * alpha)
        edge = QColor(110, 176, 255)
        edge.setAlphaF(0.0)
        gradient.setColorAt(0.0, center)
        gradient.setColorAt(0.4, middle)
        gradient.setColorAt(0.75, tail)
        gradient.setColorAt(1.0, edge)

        painter.setBrush(gradient)
        painter.drawEllipse(QPointF(width / 2, 0.0), spread, spread)
        painter.restore()

    def _hero_center_y(self, p: float) -> float:
        return self.height() / 2 - self.HERO_EXPANDED_OFFSET * p

    def _hero_center_x(self) -> float:
        """时间文字水平锚点：收起对齐胶囊中心，展开对齐面板中心，过程平滑跟随。"""
        collapsed_center = self._collapsed_left() + self._collapsed_base_width() / 2
        expanded_center = self._expanded_left() + self.EXPANDED_SIZE[0] / 2
        p = _clamp01(self.spring_p)
        return collapsed_center + (expanded_center - collapsed_center) * p - self.x()

    def _paint_hero_time(self, painter: QPainter, p: float, alpha: float = 1.0) -> float:
        music = _clamp01(self.music_p)
        base_font = self.HERO_FONT_COLLAPSED + (
            self.HERO_FONT_EXPANDED - self.HERO_FONT_COLLAPSED
        ) * p
        playing_font = self.HERO_FONT_COLLAPSED + (
            self.MEDIA_TIME_FONT - self.HERO_FONT_COLLAPSED
        ) * p
        font_px = base_font + (playing_font - base_font) * music
        rounded_px = max(8, int(round(font_px)))

        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPixelSize(rounded_px)
        font.setWeight(700 if rounded_px >= 18 else 600)
        painter.setFont(font)
        painter.setPen(_faded(WHITE, alpha))

        text = self.time_full if p > 0.2 else self.time_short
        center_y = self._hero_center_y(p)
        if not text or alpha <= 0.01:
            return center_y

        metrics = painter.fontMetrics()
        center_x = self._hero_center_x()
        if music > 0.01:
            # 播放模式：贴左对齐，展开过程中只跟随 y 变化，不横向跳动
            music_x = self.MEDIA_TIME_X + metrics.horizontalAdvance(text) / 2
            base_y = self._hero_center_y(0.0)
            music_y = base_y + (self.MEDIA_TIME_Y - base_y) * p
            center_x = center_x + (music_x - center_x) * music
            center_y = center_y + (music_y - center_y) * music

        line_height = metrics.height()
        target = QRectF(
            center_x - self.width() / 2,
            center_y - line_height / 2,
            float(self.width()),
            float(line_height),
        )
        painter.drawText(target, Qt.AlignmentFlag.AlignCenter, text)
        return center_y

    def _paint_pill_song(self, painter: QPainter, alpha: float) -> None:
        """收起态中间的歌名，过长时来回滚动。"""
        if alpha <= 0.02:
            return
        title = self._pill_title()
        if not title:
            return

        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPixelSize(11)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(_faded(WHITE, alpha * 0.9))

        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(title)
        region = self._pill_song_rect()
        max_width = region.width()
        region_left = region.left()
        center_y = self.height() / 2

        painter.save()
        painter.setClipRect(QRectF(region_left, 0.0, max_width, float(self.height())))
        if text_width <= max_width:
            painter.drawText(
                QRectF(region_left, center_y - metrics.height() / 2, max_width, float(metrics.height())),
                Qt.AlignmentFlag.AlignCenter,
                title,
            )
        else:
            offset = self._marquee_offset(text_width - max_width)
            painter.drawText(
                QRectF(
                    region_left - offset,
                    center_y - metrics.height() / 2,
                    text_width + 4,
                    float(metrics.height()),
                ),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                title,
            )
        painter.restore()

    def _paint_pill_cover(self, painter: QPainter, alpha: float) -> None:
        """收起播放态：歌名左侧的小专辑封面。"""
        if alpha <= 0.02:
            return
        size = self.PILL_COVER_SIZE
        rect = self._pill_layout()[1]
        radius = 6.0
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)
        if self._cover_image is not None:
            self._draw_cover_image(painter, rect, self._cover_image, alpha)
        else:
            gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            top = QColor(48, 48, 54)
            top.setAlphaF(0.9 * alpha)
            bottom = QColor(20, 20, 24)
            bottom.setAlphaF(0.95 * alpha)
            gradient.setColorAt(0.0, top)
            gradient.setColorAt(1.0, bottom)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawRoundedRect(rect, radius, radius)
            self._draw_music_note(
                painter,
                rect.center().x(),
                rect.center().y(),
                size * 0.5,
                _faded(WHITE, alpha * 0.5),
            )
        painter.restore()

    def _paint_volume_wave(self, painter: QPainter, alpha: float) -> None:
        """歌名右侧的音量波形：5 根圆角竖条，填充封面主色衍生的垂直渐变。"""
        if alpha <= 0.02:
            return
        left = self._pill_layout()[2]
        center_y = self.height() / 2.0
        fade = min(1.0, alpha)
        # 整组共用一条垂直渐变，柱子高低变化时颜色不跟着压缩变形
        gradient = QLinearGradient(
            0.0,
            center_y - self.PILL_WAVE_MAX_H / 2.0,
            0.0,
            center_y + self.PILL_WAVE_MAX_H / 2.0,
        )
        for position, color in self._wave_stops:
            stop = QColor(color)
            stop.setAlphaF(fade)
            gradient.setColorAt(position, stop)

        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        for index in range(self.PILL_WAVE_BARS):
            height = max(1.0, self._wave_heights[index])
            x = left + index * (self.PILL_WAVE_BAR_W + self.PILL_WAVE_GAP)
            top = center_y - height / 2.0
            painter.drawRoundedRect(
                QRectF(x, top, self.PILL_WAVE_BAR_W, height),
                self.PILL_WAVE_BAR_W / 2.0,
                self.PILL_WAVE_BAR_W / 2.0,
            )
        painter.restore()

    def _poll_volume(self) -> None:
        """读取 Windows 当前媒体音量（主音量），失败时保留上一次数值。"""
        try:
            if self._volume_endpoint is None:
                import comtypes
                from pycaw.pycaw import AudioUtilities

                comtypes.CoInitialize()
                device = AudioUtilities.GetSpeakers()
                endpoint = getattr(device, "EndpointVolume", None)
                if endpoint is None:
                    from ctypes import POINTER, cast
                    from pycaw.pycaw import IAudioEndpointVolume

                    interface = device.Activate(
                        IAudioEndpointVolume._iid_,
                        int(getattr(comtypes, "CLSCTX_ALL", 23)),
                        None,
                    )
                    endpoint = cast(interface, POINTER(IAudioEndpointVolume))
                self._volume_endpoint = endpoint
            self._volume_level = _clamp01(
                float(self._volume_endpoint.GetMasterVolumeLevelScalar())
            )
            self._volume_failures = 0
        except Exception:
            self._volume_endpoint = None
            self._volume_failures += 1
            if self._volume_failures >= 5:
                self.volume_timer.stop()

    def _sync_wave_timer(self) -> None:
        """仅在收起胶囊可见时运行动画；暂停后等柱子回落后再停表。"""
        playing = bool(self.media and self.media.get("playing"))
        active = (
            (not self.expanded)
            and self.pill_p > 0.05
            and self._has_song_info()
            and (playing or not self._wave_settled())
        )
        if active:
            if not self.wave_timer.isActive():
                self.wave_timer.start()
            return
        if self.wave_timer.isActive():
            self.wave_timer.stop()
        for index in range(self.PILL_WAVE_BARS):
            self._wave_heights[index] = self.PILL_WAVE_MIN_H
            self._wave_velocities[index] = 0.0
        self.update()

    def _wave_settled(self) -> bool:
        """波形是否已静止在最低高度。"""
        return all(
            abs(height - self.PILL_WAVE_MIN_H) < 0.2 and abs(velocity) < 0.6
            for height, velocity in zip(self._wave_heights, self._wave_velocities)
        )

    def _on_wave_tick(self) -> None:
        playing = bool(self.media and self.media.get("playing"))
        # 用平方根映射，低音量时也能看出跳动幅度
        amplitude = math.sqrt(max(0.0, self._volume_level)) if playing else 0.0
        dt = 0.033
        omega = 20.0
        damping = 0.72
        self._wave_phase += dt
        for index in range(self.PILL_WAVE_BARS):
            if playing:
                osc = 0.5 + 0.5 * math.sin(
                    self._wave_phase * self.WAVE_OMEGAS[index]
                    + self.WAVE_PHASES[index]
                )
                target = self.PILL_WAVE_MIN_H + (
                    self.PILL_WAVE_MAX_H - self.PILL_WAVE_MIN_H
                ) * amplitude * (0.3 + 0.7 * osc)
            else:
                target = self.PILL_WAVE_MIN_H
            height = self._wave_heights[index]
            velocity = self._wave_velocities[index]
            accel = (
                omega * omega * (target - height) - 2.0 * damping * omega * velocity
            )
            velocity += accel * dt
            height += velocity * dt
            self._wave_heights[index] = max(
                1.0, min(self.PILL_WAVE_MAX_H * 1.1, height)
            )
            self._wave_velocities[index] = velocity
        self.update()
        if not playing and self._wave_settled():
            self.wave_timer.stop()

    def _paint_date(self, painter: QPainter, p: float, hero_y: float, alpha: float = 1.0) -> None:
        alpha = _clamp01((p - 0.5) / 0.35) * _clamp01(alpha)
        if alpha <= 0.01 or not self.date_text:
            return

        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPixelSize(11)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(_faded(WHITE, alpha))

        center_y = hero_y + self.DATE_OFFSET
        line_height = painter.fontMetrics().height()
        center_x = self._hero_center_x()
        target = QRectF(
            center_x - self.width() / 2,
            center_y - line_height / 2,
            float(self.width()),
            float(line_height),
        )
        painter.drawText(target, Qt.AlignmentFlag.AlignCenter, self.date_text)

    def _paint_pomodoro_card(self, painter: QPainter, p: float) -> None:
        """番茄钟卡片：标题、大时间框、预计结束、预设/微调与开始取消。"""
        p = _clamp01(p)
        if p <= 0.02:
            return

        painter.save()
        painter.setOpacity(p)
        slide = (1.0 - p) * 8.0

        # 标题：番茄图标 + 文案
        title_y = self.POMODORO_TITLE_Y + slide
        _draw_tomato(
            painter,
            self.POMODORO_TITLE_X + 6.0,
            title_y,
            13.0,
            _faded(POMODORO_TINT, 0.96),
        )
        title_font = QFont("Segoe UI")
        title_font.setPixelSize(13)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(_faded(WHITE, 0.94))
        painter.drawText(
            QRectF(self.POMODORO_TITLE_X + 18.0, title_y - 10.0, 120.0, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "番茄钟",
        )

        # 主时间框
        box = self._pomo_time_rect().translated(0.0, slide)
        painter.setPen(QPen(QColor(255, 255, 255, 20), 1))
        painter.setBrush(QColor(255, 255, 255, 12))
        painter.drawRoundedRect(box, 12.0, 12.0)
        time_font = QFont("Consolas")
        time_font.setPixelSize(30)
        time_font.setBold(True)
        painter.setFont(time_font)
        painter.setPen(_faded(WHITE, 0.86 if self.pomo_running else 0.97))
        painter.drawText(
            box,
            Qt.AlignmentFlag.AlignCenter,
            self._format_pomo_clock(self._pomo_display_seconds()),
        )

        # 预计结束时间
        end_font = QFont("Segoe UI")
        end_font.setPixelSize(11)
        end_font.setBold(False)
        painter.setFont(end_font)
        painter.setPen(_faded(WHITE, 0.55))
        painter.drawText(
            QRectF(
                0.0,
                self.POMODORO_END_Y + slide - 9.0,
                float(self.width()),
                18.0,
            ),
            Qt.AlignmentFlag.AlignCenter,
            f"预计结束：{self._pomo_end_text()}",
        )

        # 快捷预设
        for minutes, rect in self._pomo_preset_rects():
            chip = rect.translated(0.0, slide)
            hovered = self._pomo_hover == f"preset:{minutes}"
            active = not self.pomo_running and minutes * 60 == self.pomo_seconds
            self._paint_pomo_chip(painter, chip, f"{minutes}min", hovered, active)

        # 微调
        for delta, label, rect in self._pomo_tune_rects():
            chip = rect.translated(0.0, slide)
            hovered = self._pomo_hover == f"tune:{delta}"
            self._paint_pomo_chip(painter, chip, label, hovered, False)

        # 底部操作按钮
        for key, rect in self._pomo_button_rects():
            button = rect.translated(0.0, slide)
            if key == "start":
                self._paint_pomo_start(painter, button)
            else:
                self._paint_pomo_cancel(painter, button)

        painter.restore()

    def _paint_pomo_chip(
        self,
        painter: QPainter,
        rect: QRectF,
        text: str,
        hovered: bool,
        active: bool,
    ) -> None:
        fade = 0.55 if self.pomo_running else 1.0
        radius = rect.height() / 2.0
        bg_alpha = 30 if hovered else 16
        if self.pomo_running:
            bg_alpha = int(bg_alpha * 0.6)
        painter.setBrush(QColor(255, 255, 255, bg_alpha))
        if active:
            painter.setPen(QPen(_faded(CLIP_BLUE, 0.75 * fade), 1.0))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, radius, radius)

        font = QFont("Segoe UI")
        font.setPixelSize(10)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(_faded(WHITE, (0.92 if hovered else 0.78) * fade))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_pomo_start(self, painter: QPainter, rect: QRectF) -> None:
        radius = rect.height() / 2.0
        hovered = self._pomo_hover == "start"
        if self.pomo_running:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 14))
            painter.drawRoundedRect(rect, radius, radius)
            text_color = _faded(WHITE, 0.45)
            label = "进行中"
        else:
            if self.pomo_seconds <= 0:
                fill = QColor(255, 255, 255, 18)
                text_color = _faded(WHITE, 0.40)
            else:
                fill = CLIP_BLUE.lighter(112) if hovered else QColor(CLIP_BLUE)
                text_color = WHITE
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, radius, radius)
            label = "开始"

        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(text_color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

    def _paint_pomo_cancel(self, painter: QPainter, rect: QRectF) -> None:
        radius = rect.height() / 2.0
        hovered = self._pomo_hover == "cancel"
        painter.setBrush(QColor(255, 255, 255, 12 if hovered else 0))
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1.0))
        painter.drawRoundedRect(rect, radius, radius)
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(_faded(WHITE, 0.86))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "取消")

    def _paint_media_card(self, painter: QPainter, card: float) -> None:
        """播放中的媒体卡片：左侧封面，右侧歌名/歌手、进度条（两端时间）与控制按钮。"""
        if card <= 0.02 or not self.media or not self.media.get("playing"):
            return

        card = _clamp01(card)
        slide = (1.0 - card) * 8.0
        cover_rect = self._media_cover_rect().translated(0.0, slide)
        self._paint_media_cover(painter, cover_rect, card)
        self._paint_media_text(painter, card, slide)
        self._paint_progress(painter, card)
        self._paint_media_buttons(painter, card)
        self._paint_media_clock(painter, card)

    def _paint_media_clock(self, painter: QPainter, card: float) -> None:
        """控制行左侧的当前时间，替代参考布局里的来源 logo。"""
        text = self.time_full or self.time_short
        if not text or card <= 0.01:
            return
        font = QFont("Segoe UI")
        font.setPixelSize(int(self.MEDIA_CLOCK_FONT))
        font.setBold(True)
        painter.save()
        painter.setFont(font)
        painter.setPen(_faded(WHITE, card * 0.88))
        metrics = painter.fontMetrics()
        painter.drawText(
            QRectF(
                self.MEDIA_CARD_PADDING,
                self.MEDIA_BUTTON_Y - metrics.height() / 2.0,
                float(metrics.horizontalAdvance(text)) + 4.0,
                float(metrics.height()),
            ),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )
        painter.restore()

    def _paint_media_cover(self, painter: QPainter, rect: QRectF, card: float) -> None:
        """专辑封面：异步读取，加载中或没有封面时显示深色渐变占位图。"""
        swap = _clamp01(self._media_swap_p)
        has_prev = self._prev_cover is not None
        radius = self.MEDIA_COVER_RADIUS

        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)

        if has_prev:
            self._draw_cover_image(painter, rect, self._prev_cover, card * (1.0 - swap))

        alpha = card * (swap if has_prev else 1.0)
        if self._cover_image is not None:
            self._draw_cover_image(painter, rect, self._cover_image, alpha)
        else:
            self._draw_cover_placeholder(painter, rect, alpha)
        painter.restore()

        # 细白描边，与主岛黑色玻璃风格保持一致
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawRoundedRect(
            rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5
        )
        painter.restore()

    @staticmethod
    def _draw_cover_image(
        painter: QPainter, rect: QRectF, image: QImage, alpha: float
    ) -> None:
        if alpha <= 0.01 or image is None or image.isNull():
            return
        # 按封面区域比例中心裁切后等比缩放，保证图片不变形
        target_ratio = rect.width() / max(1.0, rect.height())
        width = float(image.width())
        height = float(image.height())
        if width / max(1.0, height) > target_ratio:
            crop_w = height * target_ratio
            source = QRectF((width - crop_w) / 2.0, 0.0, crop_w, height)
        else:
            crop_h = width / target_ratio
            source = QRectF(0.0, (height - crop_h) / 2.0, width, crop_h)
        painter.save()
        painter.setOpacity(_clamp01(alpha))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(rect, image, source)
        painter.restore()

    def _draw_cover_placeholder(self, painter: QPainter, rect: QRectF, alpha: float) -> None:
        if alpha <= 0.01:
            return
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        top = QColor(40, 40, 46)
        top.setAlphaF(0.92 * alpha)
        bottom = QColor(16, 16, 20)
        bottom.setAlphaF(0.95 * alpha)
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(1.0, bottom)

        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(
            rect, self.MEDIA_COVER_RADIUS, self.MEDIA_COVER_RADIUS
        )
        self._draw_music_note(
            painter,
            rect.center().x(),
            rect.center().y(),
            min(rect.width(), rect.height()) * 0.36,
            _faded(WHITE, alpha * 0.55),
        )
        painter.restore()

    @staticmethod
    def _draw_music_note(
        painter: QPainter, center_x: float, center_y: float, size: float, color: QColor
    ) -> None:
        """占位图中间的简约音符：符头 + 符干 + 小旗。"""
        head_w = size * 0.62
        head_h = size * 0.46
        head_x = center_x - size * 0.16
        head_y = center_y + size * 0.34
        stem_x = head_x + head_w / 2.0 - 0.4

        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(head_x, head_y), head_w / 2.0, head_h / 2.0)

        pen = QPen(color, max(1.2, size * 0.1))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(
            QPointF(stem_x, head_y), QPointF(stem_x, center_y - size * 0.46)
        )

        flag = QPainterPath()
        flag.moveTo(stem_x, center_y - size * 0.46)
        flag.quadTo(
            stem_x + size * 0.36,
            center_y - size * 0.34,
            stem_x + size * 0.2,
            center_y - size * 0.08,
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(flag)
        painter.restore()

    def _paint_media_text(self, painter: QPainter, card: float, slide: float) -> None:
        """歌名（优先、单行省略）与歌手（字号更小、颜色弱化）。"""
        rect = self._media_info_rect()
        title = (self.media.get("title") or "").strip() or "未知曲目"
        artist = (self.media.get("artist") or "").strip()
        swap = _clamp01(self._media_swap_p)
        cross = bool(self._prev_title or self._prev_artist)

        painter.save()
        painter.setClipRect(rect)
        if cross and swap < 0.999:
            self._draw_media_text_lines(
                painter, rect, self._prev_title, self._prev_artist,
                card * (1.0 - swap), slide,
            )
        self._draw_media_text_lines(
            painter, rect, title, artist, card * (swap if cross else 1.0), slide
        )
        painter.restore()

    def _draw_media_text_lines(
        self,
        painter: QPainter,
        rect: QRectF,
        title: str,
        artist: str,
        alpha: float,
        slide: float,
    ) -> None:
        if alpha <= 0.01:
            return
        painter.save()

        title_font = QFont("Segoe UI")
        title_font.setPixelSize(17)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(_faded(WHITE, alpha))
        metrics = painter.fontMetrics()
        if title:
            shown = metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(rect.width()))
            title_y = self.MEDIA_TITLE_Y + slide
            painter.drawText(
                QRectF(
                    rect.left(),
                    title_y - metrics.height() / 2.0,
                    rect.width(),
                    float(metrics.height()),
                ),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                shown,
            )

        if artist:
            artist_font = QFont("Segoe UI")
            artist_font.setPixelSize(12)
            painter.setFont(artist_font)
            painter.setPen(_faded(WHITE, alpha * 0.62))
            metrics = painter.fontMetrics()
            shown = metrics.elidedText(artist, Qt.TextElideMode.ElideRight, int(rect.width()))
            artist_y = self.MEDIA_ARTIST_Y + slide
            painter.drawText(
                QRectF(
                    rect.left(),
                    artist_y - metrics.height() / 2.0,
                    rect.width(),
                    float(metrics.height()),
                ),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                shown,
            )
        painter.restore()

    def _paint_progress(self, painter: QPainter, card: float) -> None:
        bar = self._media_progress_rect()
        duration = float(self.media.get("duration_ms") or 0) if self.media else 0
        position = self._current_position_ms()
        ratio = _clamp01(position / duration) if duration > 0 else 0.0
        radius = bar.height() / 2.0

        painter.save()
        # 进度条左右两端：当前播放时间 / 歌曲总时长
        time_font = QFont("Segoe UI")
        time_font.setPixelSize(int(self.MEDIA_PROGRESS_TIME_FONT))
        painter.setFont(time_font)
        metrics = painter.fontMetrics()
        line_height = float(metrics.height())
        text_y = self.MEDIA_BAR_Y - line_height / 2.0
        painter.setPen(_faded(WHITE, card * 0.55))
        painter.drawText(
            QRectF(
                self.MEDIA_CARD_PADDING,
                text_y,
                bar.left() - self.MEDIA_CARD_PADDING - 8.0,
                line_height,
            ),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            _format_ms(position),
        )
        if duration > 0:
            painter.drawText(
                QRectF(
                    bar.right() + 8.0,
                    text_y,
                    float(self.width()) - self.MEDIA_CARD_PADDING - bar.right() - 8.0,
                    line_height,
                ),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _format_ms(duration),
            )

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_faded(QColor(255, 255, 255, 45), card))
        painter.drawRoundedRect(bar, radius, radius)

        if ratio > 0:
            painter.setBrush(_faded(WHITE, card))
            painter.drawRoundedRect(
                QRectF(bar.left(), bar.top(), bar.width() * ratio, bar.height()),
                radius,
                radius,
            )

        if self._seeking or self._bar_hover:
            painter.setBrush(_faded(WHITE, card))
            painter.drawEllipse(
                QPointF(bar.left() + bar.width() * ratio, bar.center().y()), 4.5, 4.5
            )
        painter.restore()

    def _paint_media_buttons(self, painter: QPainter, card: float) -> None:
        playing = bool(self.media and self.media.get("playing"))

        for kind, x, y in self._media_button_positions():
            scale = (
                1.0 + self.MEDIA_BTN_HOVER_SCALE * _clamp01(self._btn_hover_p)
                if kind == self._hover_btn
                else 1.0
            )
            glyph = "pause" if (kind == "play" and playing) else kind
            self._draw_media_button(
                painter, glyph, x, y, self.MEDIA_BUTTON_SIZE * scale, _faded(WHITE, card)
            )

    @staticmethod
    def _draw_media_button(
        painter: QPainter, kind: str, center_x: float, center_y: float, size: float, color: QColor
    ) -> None:
        half = size / 2
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)

        if kind == "play":
            path = QPainterPath()
            path.moveTo(center_x - half * 0.55, center_y - half)
            path.lineTo(center_x + half * 0.9, center_y)
            path.lineTo(center_x - half * 0.55, center_y + half)
            path.closeSubpath()
            painter.drawPath(path)
        elif kind == "pause":
            bar_width = size * 0.26
            for offset in (-0.32, 0.32):
                painter.drawRoundedRect(
                    QRectF(
                        center_x + size * offset - bar_width / 2,
                        center_y - half,
                        bar_width,
                        size,
                    ),
                    1.2,
                    1.2,
                )
        else:
            direction = -1 if kind == "prev" else 1
            bar_width = size * 0.18
            painter.drawRoundedRect(
                QRectF(
                    center_x + direction * half * 0.88 - bar_width / 2,
                    center_y - half,
                    bar_width,
                    size,
                ),
                1.0,
                1.0,
            )
            path = QPainterPath()
            if direction < 0:
                path.moveTo(center_x + half * 0.5, center_y - half)
                path.lineTo(center_x - half * 0.42, center_y)
                path.lineTo(center_x + half * 0.5, center_y + half)
            else:
                path.moveTo(center_x - half * 0.5, center_y - half)
                path.lineTo(center_x + half * 0.42, center_y)
                path.lineTo(center_x - half * 0.5, center_y + half)
            path.closeSubpath()
            painter.drawPath(path)

        painter.restore()

    def _paint_extension(self, painter: QPainter) -> None:
        """悬停电池时右侧拉伸区域内的电量详情。"""
        alpha = _clamp01(self.extend_p)
        if alpha <= 0.02 or not self.battery:
            return

        percent = int(round(self.battery["percent"]))
        charging = bool(self.battery["charging"])
        low = percent < 20 and not charging

        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPixelSize(11)
        font.setBold(False)
        painter.setFont(font)
        metrics = painter.fontMetrics()

        text = f"充电中 {percent}%" if charging else f"{percent}%"
        text_width = metrics.horizontalAdvance(text)
        bolt_width = 13 if charging else 0

        left, right = self._detail_zone()
        if right - left < text_width + bolt_width:
            return
        center_x = (left + right) / 2
        center_y = self.height() / 2

        start = center_x - (text_width + bolt_width) / 2
        if charging:
            _draw_bolt(painter, start + 5, center_y, 10, _faded(WHITE, alpha))

        painter.setPen(_faded(RING_LOW if low else WHITE, alpha))
        painter.drawText(
            QRectF(
                start + bolt_width,
                center_y - metrics.height() / 2,
                text_width + 2,
                float(metrics.height()),
            ),
            Qt.AlignmentFlag.AlignCenter,
            text,
        )

    def _paint_batteries(self, painter: QPainter, p: float) -> None:
        if not self.battery:
            return

        card = _clamp01(self.card_p)
        overlay = max(card, _clamp01(self.pomo_card_p))
        percent = self.battery["percent"]
        charging = self.battery["charging"]
        expanded_alpha = _clamp01((p - 0.5) / 0.35)

        # 收起态（含播放加宽）小环：位置与前几版一致
        _paint_battery_ring(
            painter,
            self._collapsed_ring_center_x(),
            self.height() / 2,
            self.COLLAPSED_RING_SIZE,
            2,
            percent,
            charging,
            False,
            _clamp01(1.0 - p / 0.25),
        )
        # 展开默认态大环
        _paint_battery_ring(
            painter,
            self.width() - self.RING_MARGIN - self.RING_SIZE / 2,
            self.height() / 2,
            self.RING_SIZE,
            5,
            percent,
            charging,
            True,
            expanded_alpha * (1.0 - overlay),
        )
        # 音乐卡片态：电池环移到控制行最右侧（替代参考布局的点赞按钮）
        _paint_battery_ring(
            painter,
            self.width() - self.MEDIA_CARD_PADDING - self.COLLAPSED_RING_SIZE / 2,
            self.MEDIA_BUTTON_Y,
            self.COLLAPSED_RING_SIZE,
            2,
            percent,
            charging,
            False,
            expanded_alpha * card,
        )

def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Dynamic Island")
    window = IslandWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
