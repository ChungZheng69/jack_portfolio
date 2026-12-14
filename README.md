# Portfolio

A small static portfolio site: plain HTML and CSS, no framework and no build step. It is served by GitHub Pages.

## Files

- `index.html`: the page content
- `styles.css`: the styles. The theme colours are the variables at the top of the file.
- `assets/`: images. The two `placeholder-*.svg` files stand in for the project screenshots.
- `.nojekyll`: tells GitHub Pages to serve the files as they are

## Placeholders to fill in

Every placeholder in `index.html` is in `[square brackets]` or marked with a `TODO` comment:

- **About:** your role, company or platform type, years of experience, why you're moving into fraud ops, location, and the kind of work you're open to
- **Project 1:** a one-line description, the tools used, and the link (currently `#`)
- **Project 2:** a one-line description and the tools used
- **Skills:** analytics tools, automation tools, and any other domain areas
- **Contact:** your email and LinkedIn URL
- **Screenshots:** add `assets/tns-dashboard.png` and `assets/ewallet-fraud-ops.png` (16:9, about 1600×900), then update the two `<img src>` paths

## Preview locally

Open `index.html` in a browser, or run:

```bash
python3 -m http.server 8000
```
