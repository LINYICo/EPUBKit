# Creation and export

`publication.create` generates a UUID if no identifier is supplied. Explicit accessibility metadata uses the same `metadata` field/value list as DC metadata, with the W3C property names in [Accessibility](accessibility.md). Draft metadata uses the same entry contract in `extra`.

TXT is UTF-8, one paragraph per line plus heading. JSON uses text blocks with tags p, h1–h6, pre or blockquote. Static XHTML retains original bytes unless viewport processing is required; HTML conversion normalizes markup. Default chapter paths are `EPUB/text/chapter-0001.xhtml` etc. NAV follows chapter order; first depth is zero and increases by at most one.

They use `EPUB/images/`, `EPUB/styles/` and `EPUB/fonts/`. Supported image inputs are single-frame PNG/JPEG/GIF/WebP; CSS is UTF-8. Cover names an imported image exactly and supplies title/alt; it creates a cover page. Explicitly link assets from XHTML/CSS. Ordinary absolute HTTP/HTTPS, mailto and tel XHTML hyperlinks follow the same reference policy as existing-book edits; the user decides their content and destinations. External resource loads and embedded data URIs remain outside the supported creation scope. No implicit CSS, fitting or asset discovery.

`layout="pre-paginated"` requires width/height viewport for every chapter and optional cover; existing viewport must agree. Reflowable rejects viewports. Mixed layout and arbitrary SVG spine authoring are outside scope. Inputs and generated XML are bounded; combined imports are limited to 128 MiB.

`publication.export` requires a distinct output. HTML/XHTML require a selected resource; TXT/JSON default to linear XHTML Spine. XHTML exports exact member bytes; HTML normalizes supported namespace markup, TXT extracts text and JSON includes text/markup. Export is bounded to 128 MiB, rejects protected/legacy input and uncertain markup, never overwrites and reports losses and digests. It does not bundle assets or write/validate an EPUB.

Bundle export (`format=bundle`, `.zip`, no resource filter) copies all native file members of an unprotected EPUB 3 under `publication/`, retaining relative links and embedded assets, and writes `manifest.json` with the package path, spine and resource paths. ZIP metadata and directory entries are not retained. The native content is not sanitized or rendered, and remote assets are not fetched. Size and collision guards apply.
