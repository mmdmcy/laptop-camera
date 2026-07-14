# Laptop Camera

A tiny native Linux desktop camera preview built with GTK4 and GStreamer. It uses the laptop camera directly through V4L2; there is no browser, WebView, server, recording service, or network access.

## Features

- Start and stop the live camera preview.
- Mirror the preview for a more natural webcam view.
- Save a still PNG snapshot to `~/Pictures/Laptop Camera/`.
- Toggle fullscreen.
- Keyboard shortcuts: `Space` camera, `M` mirror, `F` fullscreen, `Ctrl+Q` quit.

## Run

```bash
./run.sh
```

The default device is `/dev/video0`. To try another V4L2 device:

```bash
LAPTOP_CAMERA_DEVICE=/dev/video0 ./run.sh
```

## Requirements

The app expects the system GTK4, GStreamer, GStreamer video plugins, and PyGObject packages. On Debian/Ubuntu, the usual package set is:

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-gstreamer-1.0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good
```

## License

MIT. See [LICENSE](LICENSE).
