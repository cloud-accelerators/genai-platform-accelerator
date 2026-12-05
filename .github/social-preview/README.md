# Social preview

The image GitHub shows when someone shares a link to this repository. It's uploaded by hand in **Settings → General → Social preview**, a section GitHub only shows on public repositories.

| File | What it is |
|---|---|
| `index.html` | The source: the product name, a one-line description and the [layers diagram](../../docs/architecture/accelerator-layers.drawio.svg) |
| `social-preview.png` | The image to upload, 1280×640 |

`index.html` uses the diagram in `docs/architecture/`, so the image picks up changes to it. To make the PNG again, from the repository root on macOS with Google Chrome installed:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --hide-scrollbars --window-size=1280,640 --screenshot="$PWD/.github/social-preview/social-preview.png" "file://$PWD/.github/social-preview/index.html"
```

Check the new image, then upload it in the repository's settings. GitHub keeps its own copy, so changing the file here doesn't change what links show.
