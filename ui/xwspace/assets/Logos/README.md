# Logos

The Moonrise logo as SVG files. The letters are drawn shapes, not type, so the files need no font.

| File | Ink | Use |
| --- | --- | --- |
| `xw-moonrise.svg` | One colour: `currentColor` for letters and moon | Inline in markup, so it takes the CSS `color`. As an `<img>` it draws in black. |
| `xw-moonrise-on-dark.svg` | Letters #D3D9D4 (`palette-lunar`), moon #E0A07A (`palette-copper`) | On dark surfaces, canvases, and photos, where you cannot inline the SVG |
| `xw-moonrise-on-light.svg` | Letters #212A31 (`palette-void`), moon #8F4622 (`palette-copper-deep`) | On light surfaces and in print, where you cannot inline the SVG |
| `xw-favicon.svg` | The on-dark mark on a #212A31 square, 64 x 64 | Browser tabs and app icons |

- The mark uses `viewBox="0 8 92 48"`. The content fills it with a 2.5-unit margin.
- Keep clear space equal to the height of the half-moon on every side. Do not show the mark smaller than 16px high.
