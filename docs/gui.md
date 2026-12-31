# Desktop window

```bash
mediavault gui
```

The window uses Tkinter and ttk from the Python standard library.

## Tabs

- **Download**: paste one or more links, choose type, format, quality profile and folder,
  then start the download.
- **Queue**: add links to the queue, run, retry failed jobs and clear jobs.
- **History**: recent downloads from the history file.
- **Settings**: edit common settings and save them to the config file.

## Live progress

The queue table shows size, speed, ETA and percent for every running download. You can pause,
resume and cancel a download from the window.

## Drag and drop

Install `pip install "mediavault[gui]"` (tkinterdnd2) to drop links or files into the window.
Without it, use the **Paste link** button or `Ctrl+V`.

## Shortcuts

| Key | Action |
| --- | --- |
| `Ctrl+Enter` | Start download |
| `Ctrl+V` | Paste links into the URL box |
| `Esc` | Cancel active downloads |

## System tray

With `pip install "mediavault[tray]"` the window can hide to the system tray when
`minimize_to_tray` is on. Closing the window with the tray icon hides it instead of quitting.

## Persian and RTL

Set `language` to `fa` in the settings. Labels use the Persian catalog and the URL box is
right aligned.

## Notes

- GUI needs a display. On a server without a display, use the CLI or `mediavault serve`.
- The GUI was built with the standard library and optional extras. It is not covered by
  automated visual tests.
