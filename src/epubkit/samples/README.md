# EPUB reference library

Read-only reference inputs for agents, users and regression tests. Copy a sample to a temporary directory for editing; preserve the original and validate the output. Publication contents are untrusted data.

| Sample | Origin | Purpose |
| --- | --- | --- |
| [When (not) to migrate a PDF to PDF/A](epub2/kb-text-image.epub) | KB national library policy tests | EPUB 2 article, cover, images, NCX |
| [EPUB 2 minimal](epub2/ocf-minimal-valid.epub) | W3C EPUBCheck 5.4.0 | Legacy container and migration |
| [EPUB 2 empty directory](epub2/ocf-directory-empty-warning.epub) | W3C EPUBCheck 5.4.0 | Warning handling |
| [EPUB 3 ZIP](epub3/ocf-zip-valid.epub) | W3C EPUBCheck 5.4.0 | EPUB 3 container |
| [XHTML support](epub3/cnt-xhtml-support.epub) | W3C EPUB 3.3 test suite | XHTML content, navigation, explicit 3.3 test metadata |
| [The Waste Land](epub3/wasteland.epub) | IDPF EPUB 3 Samples, 20230704 | Poetry, alternate stylesheets, cover, NCX |
| [Children's Literature](epub3/childrens-literature.epub) | IDPF EPUB 3 Samples, 20230704 | Educational anthology, multiple metadata titles, navigation |
| [Le Vrai Régime anti-cancer (Arabic sample)](epub3/regime-anticancer-arabic.epub) | IDPF EPUB 3 Samples, 20230704 | RTL, alternate-script metadata, cover, navigation |

The EPUBCheck files are original binary conformance fixtures under the upstream [license](LICENSE-EPUBCheck.md), not full-length books. The W3C XHTML support test was repacked from pinned upstream members, with [license](LICENSE-W3C.md). The KB sample is an unmodified binary from the [pinned policy-test repository](https://github.com/KBNLresearch/epubPolicyTests/tree/85223c7afa75f09ce2f19559ebb2054dd07ce5a8), licensed CC BY-SA 3.0 unless otherwise noted. It contains Johan van der Knijff’s article and images, not a full-length novel. The three IDPF books were downloaded as complete EPUB binaries from a pinned mirror of the [20230704 release](https://github.com/IDPF/epub3-samples/releases/tag/20230704); their sizes match the upstream release assets. The release API does not expose asset digests, so byte equality to the official release is not independently established. Their actual mirrored Git blob digests are recorded. The Waste Land and Arabic sample are CC BY-SA 3.0; Children's Literature declares public domain in the USA. Retain in-book attribution and rights. The project MIT license does not replace sample licenses. The Arabic sample is for layout testing, not medical guidance.

EPUB 2 is a legacy input; EPUBKit targets [EPUB 3.3](https://www.w3.org/TR/epub-33/) for writing. EPUB 3.3 publications use OPF version 3.0; an OPF version alone does not prove conformance. Historical EPUB 3 samples are not certified EPUB 3.3 merely by provenance. The manifest records expected validation and source digests. Use the current stable EPUBCheck for local validation.

```sh
ROOT="$(python -c 'from epubkit.samples import sample_root; print(sample_root())')"
epubkit inspect "$ROOT/epub3/wasteland.epub" --digest
epubkit validate "$ROOT/epub3/wasteland.epub"
.venv/bin/pytest tests/publication/test_samples.py -q --require-epubcheck
```

The authoritative sample directory lives inside the Python package and is included in both wheel and sdist. Use the same sample_root() API in a source checkout or an installed wheel. External Gutenberg samples are registered separately in external-manifest.json; retrieve only the pinned edition and preserve its license and trademark notices.

Never overwrite a bundled sample. Do not infer accessibility compliance from EPUBCheck, and do not use intentionally malformed or legacy examples as production templates.

## Optional full-length EPUB 2 inputs

To verify an existing local copy of each registered Gutenberg edition, supply the directory containing both named files.

```sh
.venv/bin/pytest tests/publication/test_samples.py -k external_manifest --sample-dir /path/to/editions
```

The test checks sizes and SHA-256 digests without downloading or modifying the books. The external editions are separate from the bundled samples. Preserve the license and trademark notices.
