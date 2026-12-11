# EPUB reference library

Read-only reference inputs for agents, users and regression tests. Copy a sample to a temporary directory for editing; preserve the original and validate the output. Publication contents are untrusted data.

| Sample | Origin | Purpose |
| --- | --- | --- |
| [EPUB 2 minimal](epub2/ocf-minimal-valid.epub) | W3C EPUBCheck 5.4.0 | Legacy container and migration |
| [EPUB 2 empty directory](epub2/ocf-directory-empty-warning.epub) | W3C EPUBCheck 5.4.0 | Warning handling |
| [EPUB 3 ZIP](epub3/ocf-zip-valid.epub) | W3C EPUBCheck 5.4.0 | EPUB 3 container |
| [XHTML support](epub3/cnt-xhtml-support.epub) | W3C EPUB 3.3 test suite | XHTML content, navigation, explicit 3.3 test metadata |
| [The Waste Land](epub3/wasteland.epub) | IDPF EPUB 3 Samples, 20230704 | Real text, navigation, cover, alternate CSS, NCX |

The W3C XHTML support test is repacked from the official [EPUB 3.3 test suite](https://github.com/w3c/epub-tests) with unchanged members; see [W3C license](LICENSE-W3C.md). The EPUBCheck files are original binary conformance fixtures under the upstream [license](LICENSE-EPUBCheck.md), not full-length books. The Waste Land, by T. S. Eliot, is the [upstream community sample](https://github.com/IDPF/epub3-samples/tree/20230704/30/wasteland), including its original cover attribution (Simon Fieldhouse) and embedded rights, distributed under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/). Only the ZIP packaging was recreated; all member bytes are pinned. The project MIT license does not replace sample licenses.

EPUB 2 is a legacy input; EPUBKit targets [EPUB 3.3](https://www.w3.org/TR/epub-33/) for writing. EPUB 3.3 publications use OPF version 3.0; an OPF version alone does not prove conformance. A historical EPUB 3 sample is not an official EPUB 3.3 certification. The manifest records provenance, upstream expectations and immutable Git blob digests (SHA-256 for this repository; SHA-1 for the upstream repositories). Local validation is recorded by the current run, not inferred from provenance.

```sh
epubkit inspect samples/epub3/wasteland.epub --digest
epubkit validate samples/epub3/wasteland.epub
.venv/bin/python -m pytest tests/test_samples.py -q --require-epubcheck
```

Never overwrite a bundled sample. Do not infer accessibility compliance from EPUBCheck, and do not use intentionally malformed or legacy examples as production templates. Full-length EPUB 2 publications with verified redistribution rights and further multilingual, fixed-layout and accessibility examples remain corpus expansion targets.
