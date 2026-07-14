#!/usr/bin/env python3
"""A tiny native GTK4 laptop-camera preview."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gst, GstVideo, Gtk


Gst.init(None)


APP_ID = "org.localapps.LaptopCamera"
CAMERA_DEVICE = os.environ.get("LAPTOP_CAMERA_DEVICE", "/dev/video0")

CSS = """
.camera-view {
  background: #0d0f12;
  border-radius: 14px;
}

.empty-state {
  color: #9aa3af;
  font-size: 16px;
}

.control-bar {
  background: #20242b;
  border-radius: 12px;
  padding: 8px;
}

.status {
  color: #aeb7c4;
}
"""


class CameraApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )

        self._window: Gtk.ApplicationWindow | None = None
        self._picture: Gtk.Picture | None = None
        self._empty_state: Gtk.Label | None = None
        self._status_label: Gtk.Label | None = None
        self._power_button: Gtk.Button | None = None
        self._mirror_button: Gtk.ToggleButton | None = None
        self._snapshot_button: Gtk.Button | None = None
        self._fullscreen_button: Gtk.Button | None = None

        self._pipeline: Gst.Pipeline | None = None
        self._bus: Gst.Bus | None = None
        self._sink: Gst.Element | None = None
        self._flip: Gst.Element | None = None
        self._running = False
        self._mirrored = False

        self._frame_lock = threading.Lock()
        self._pending_frame: tuple[bytes, int, int, int] | None = None
        self._frame_source_queued = False
        self._last_texture: Gdk.Texture | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._install_css()
            self._build_window()
            self._install_actions()

        self._window.present()

    def do_shutdown(self) -> None:
        self.stop_camera(status_text="Camera off")
        Gtk.Application.do_shutdown(self)

    def _install_css(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_display(
            display,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _build_window(self) -> None:
        self._window = Gtk.ApplicationWindow(application=self)
        self._window.set_title("Laptop Camera")
        self._window.set_default_size(960, 700)
        self._window.connect("close-request", self._on_close_request)

        header = Gtk.HeaderBar()
        header.set_title_widget(Gtk.Label(label="Laptop Camera"))
        self._window.set_titlebar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(12)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)
        self._window.set_child(root)

        preview = Gtk.Overlay()
        preview.add_css_class("camera-view")
        preview.set_hexpand(True)
        preview.set_vexpand(True)
        root.append(preview)

        self._picture = Gtk.Picture()
        self._picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._picture.set_can_shrink(True)
        self._picture.set_hexpand(True)
        self._picture.set_vexpand(True)
        preview.set_child(self._picture)

        self._empty_state = Gtk.Label(label="Camera is off\nPress Start camera to begin")
        self._empty_state.add_css_class("empty-state")
        self._empty_state.set_justify(Gtk.Justification.CENTER)
        self._empty_state.set_halign(Gtk.Align.CENTER)
        self._empty_state.set_valign(Gtk.Align.CENTER)
        preview.add_overlay(self._empty_state)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls.add_css_class("control-bar")
        root.append(controls)

        self._status_label = Gtk.Label(label=f"Ready · {CAMERA_DEVICE}")
        self._status_label.add_css_class("status")
        self._status_label.set_xalign(0)
        self._status_label.set_hexpand(True)
        controls.append(self._status_label)

        self._power_button = Gtk.Button(label="Start camera")
        self._power_button.add_css_class("suggested-action")
        self._power_button.set_tooltip_text("Start or stop the camera (Space)")
        self._power_button.connect("clicked", lambda _button: self.toggle_camera())
        controls.append(self._power_button)

        self._mirror_button = Gtk.ToggleButton(label="Mirror")
        self._mirror_button.set_tooltip_text("Flip the preview horizontally (M)")
        self._mirror_button.connect("toggled", self._on_mirror_toggled)
        controls.append(self._mirror_button)

        self._snapshot_button = Gtk.Button(label="Snapshot")
        self._snapshot_button.set_sensitive(False)
        self._snapshot_button.set_tooltip_text("Save the current frame to Pictures")
        self._snapshot_button.connect("clicked", lambda _button: self.save_snapshot())
        controls.append(self._snapshot_button)

        self._fullscreen_button = Gtk.Button(label="Fullscreen")
        self._fullscreen_button.set_tooltip_text("Toggle fullscreen (F)")
        self._fullscreen_button.connect(
            "clicked", lambda _button: self.toggle_fullscreen()
        )
        controls.append(self._fullscreen_button)

    def _install_actions(self) -> None:
        actions = {
            "toggle-camera": lambda: self.toggle_camera(),
            "mirror": lambda: self._toggle_mirror_from_action(),
            "fullscreen": lambda: self.toggle_fullscreen(),
        }

        for name, callback in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _parameter, cb=callback: cb())
            self.add_action(action)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda _action, _parameter: self.quit())
        self.add_action(quit_action)

        self.set_accels_for_action("app.toggle-camera", ["space"])
        self.set_accels_for_action("app.mirror", ["m"])
        self.set_accels_for_action("app.fullscreen", ["f"])
        self.set_accels_for_action("app.quit", ["<Primary>q"])

    def toggle_camera(self) -> None:
        if self._running:
            self.stop_camera()
        else:
            self.start_camera()

    def start_camera(self) -> None:
        if self._running:
            return

        self._set_status(f"Starting camera · {CAMERA_DEVICE}")
        if self._empty_state is not None:
            self._empty_state.set_label("Starting camera…")

        try:
            pipeline = Gst.Pipeline.new("laptop-camera-pipeline")
            source = Gst.ElementFactory.make("v4l2src", "camera-source")
            flip = Gst.ElementFactory.make("videoflip", "camera-flip")
            convert = Gst.ElementFactory.make("videoconvert", "camera-convert")
            caps_filter = Gst.ElementFactory.make("capsfilter", "camera-caps")
            sink = Gst.ElementFactory.make("appsink", "camera-sink")

            elements = (pipeline, source, flip, convert, caps_filter, sink)
            if any(element is None for element in elements):
                raise RuntimeError("required GStreamer camera elements are unavailable")

            source.set_property("device", CAMERA_DEVICE)
            source.set_property("do-timestamp", True)
            flip.set_property(
                "method", "horizontal-flip" if self._mirrored else "none"
            )
            caps_filter.set_property(
                "caps", Gst.Caps.from_string("video/x-raw,format=RGB")
            )
            sink.set_property("emit-signals", True)
            sink.set_property("max-buffers", 1)
            sink.set_property("drop", True)
            sink.set_property("sync", False)

            for element in (source, flip, convert, caps_filter, sink):
                pipeline.add(element)

            if not source.link(flip):
                raise RuntimeError("could not link camera source")
            if not flip.link(convert):
                raise RuntimeError("could not link camera flip")
            if not convert.link(caps_filter):
                raise RuntimeError("could not link video converter")
            if not caps_filter.link(sink):
                raise RuntimeError("could not link camera preview")

            sink.connect("new-sample", self._on_new_sample)
            bus = pipeline.get_bus()
            bus.add_signal_watch()
            bus.connect("message", self._on_bus_message)

            self._pipeline = pipeline
            self._bus = bus
            self._sink = sink
            self._flip = flip
            self._running = True

            if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError("camera pipeline could not start")

            if self._power_button is not None:
                self._power_button.set_label("Stop camera")
                self._power_button.remove_css_class("suggested-action")
                self._power_button.add_css_class("destructive-action")
            suffix = " · mirrored" if self._mirrored else ""
            self._set_status(f"Camera on{suffix}")

        except Exception as error:
            self._release_pipeline()
            self._running = False
            self._set_idle_controls()
            if self._empty_state is not None:
                self._empty_state.set_label(
                    "Camera unavailable\nCheck the device and camera permissions"
                )
            self._set_status(f"Camera error · {error}")

    def stop_camera(self, status_text: str = "Camera off") -> None:
        self._running = False

        with self._frame_lock:
            self._pending_frame = None

        self._release_pipeline()
        self._last_texture = None

        if self._picture is not None:
            self._picture.set_paintable(None)
        if self._empty_state is not None:
            self._empty_state.set_label("Camera is off\nPress Start camera to begin")
            self._empty_state.set_visible(True)

        self._set_idle_controls()
        self._set_status(status_text)

    def _release_pipeline(self) -> None:
        pipeline = self._pipeline
        bus = self._bus
        self._pipeline = None
        self._bus = None
        self._sink = None
        self._flip = None

        if bus is not None:
            bus.remove_signal_watch()
        if pipeline is not None:
            pipeline.set_state(Gst.State.NULL)

    def _set_idle_controls(self) -> None:
        if self._power_button is not None:
            self._power_button.set_label("Start camera")
            self._power_button.remove_css_class("destructive-action")
            self._power_button.add_css_class("suggested-action")
        if self._snapshot_button is not None:
            self._snapshot_button.set_sensitive(False)

    def _on_new_sample(self, sink: Gst.Element) -> Gst.FlowReturn:
        if not self._running:
            return Gst.FlowReturn.OK

        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.ERROR

        caps = sample.get_caps()
        structure = caps.get_structure(0)
        width = int(structure.get_value("width"))
        height = int(structure.get_value("height"))
        video_info = GstVideo.VideoInfo.new_from_caps(caps)
        stride = width * 3
        if video_info is not None and video_info.stride[0] > 0:
            stride = int(video_info.stride[0])

        buffer = sample.get_buffer()
        if buffer is None:
            return Gst.FlowReturn.ERROR

        mapped_ok, mapped = buffer.map(Gst.MapFlags.READ)
        if not mapped_ok:
            return Gst.FlowReturn.ERROR

        try:
            frame_data = bytes(mapped.data)
        finally:
            buffer.unmap(mapped)

        self._queue_frame(frame_data, width, height, stride)
        return Gst.FlowReturn.OK

    def _queue_frame(self, data: bytes, width: int, height: int, stride: int) -> None:
        with self._frame_lock:
            if not self._running:
                return

            self._pending_frame = (data, width, height, stride)
            if self._frame_source_queued:
                return
            self._frame_source_queued = True

        GLib.idle_add(self._present_pending_frame)

    def _present_pending_frame(self) -> bool:
        with self._frame_lock:
            frame = self._pending_frame
            self._pending_frame = None

        if frame is None or not self._running:
            with self._frame_lock:
                self._frame_source_queued = False
            return GLib.SOURCE_REMOVE

        data, width, height, stride = frame
        try:
            texture = Gdk.MemoryTexture.new(
                width,
                height,
                Gdk.MemoryFormat.R8G8B8,
                GLib.Bytes.new(data),
                stride,
            )
        except Exception as error:
            self._set_status(f"Preview error · {error}")
            with self._frame_lock:
                self._frame_source_queued = False
            return GLib.SOURCE_REMOVE

        self._last_texture = texture
        if self._picture is not None:
            self._picture.set_paintable(texture)
        if self._empty_state is not None:
            self._empty_state.set_visible(False)
        if self._snapshot_button is not None:
            self._snapshot_button.set_sensitive(True)

        with self._frame_lock:
            if self._pending_frame is None:
                self._frame_source_queued = False
                return GLib.SOURCE_REMOVE

        return GLib.SOURCE_CONTINUE

    def _on_bus_message(self, _bus: Gst.Bus, message: Gst.Message) -> None:
        if message.type == Gst.MessageType.ERROR:
            error, _debug = message.parse_error()
            self._handle_camera_error(error.message)
        elif message.type == Gst.MessageType.EOS:
            self._handle_camera_error("camera stream ended")

    def _handle_camera_error(self, message: str) -> None:
        if not self._running:
            return

        self.stop_camera(status_text=f"Camera error · {message}")
        if self._empty_state is not None:
            self._empty_state.set_label(
                "Camera unavailable\nCheck the device and camera permissions"
            )

    def _on_mirror_toggled(self, button: Gtk.ToggleButton) -> None:
        self._mirrored = button.get_active()
        if self._flip is not None:
            self._flip.set_property(
                "method", "horizontal-flip" if self._mirrored else "none"
            )
        if self._running:
            suffix = " · mirrored" if self._mirrored else ""
            self._set_status(f"Camera on{suffix}")

    def _toggle_mirror_from_action(self) -> None:
        if self._mirror_button is not None:
            self._mirror_button.set_active(not self._mirror_button.get_active())
            return

        self._mirrored = not self._mirrored

    def save_snapshot(self) -> None:
        if self._last_texture is None:
            self._set_status("Start the camera before taking a snapshot")
            return

        destination = Path.home() / "Pictures" / "Laptop Camera"
        filename = f"camera-{datetime.now():%Y%m%d-%H%M%S}.png"
        path = destination / filename

        try:
            destination.mkdir(parents=True, exist_ok=True)
            if not self._last_texture.save_to_png(str(path)):
                raise RuntimeError("GTK could not write the PNG")
            self._set_status(f"Saved snapshot · {filename}")
        except Exception as error:
            self._set_status(f"Snapshot error · {error}")

    def toggle_fullscreen(self) -> None:
        if self._window is None:
            return

        if self._window.is_fullscreen():
            self._window.unfullscreen()
            if self._fullscreen_button is not None:
                self._fullscreen_button.set_label("Fullscreen")
        else:
            self._window.fullscreen()
            if self._fullscreen_button is not None:
                self._fullscreen_button.set_label("Windowed")

    def _set_status(self, text: str) -> None:
        if self._status_label is not None:
            self._status_label.set_label(text)

    def _on_close_request(self, _window: Gtk.ApplicationWindow) -> bool:
        self.stop_camera()
        return False


if __name__ == "__main__":
    raise SystemExit(CameraApp().run(None))
