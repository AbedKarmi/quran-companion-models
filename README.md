# Imam Assistant – Quran recognizer model

Files downloaded on demand by the Imam Assistant app (Settings → Speech recognition → Quran model).

| File | Source |
|---|---|
| `quran-encoder.int8.onnx`, `quran-decoder.int8.onnx`, `quran-tokens.txt` | [tarteel-ai/whisper-tiny-ar-quran](https://huggingface.co/tarteel-ai/whisper-tiny-ar-quran), exported to sherpa-onnx int8 (see `tools/quran_model` in the app repo) |
| `silero_vad.onnx` | Silero VAD, from the sherpa-onnx `asr-models` release |

Publish as release **model-v1** so the app finds them at
`https://github.com/AbedKarmi/imamassistant-models/releases/download/model-v1/<file>`.
The app checks each file's SHA-256 (see `lib/recognition/quran_model.dart`). If a file changes,
publish a new release tag and bump `QuranModel.version` / `baseUrl` in the app.

Check the license of the upstream model before publishing, and credit Tarteel.

## Quran CTC Enhanced (release `model-fastconformer2-v1`)

The Quran CTC recognizer (`model-fastconformer-v1`, Muno459/fastconformer-quran) trained further by
Quran Companion on ordinary phone recitations (tarteel-ai/tlog, CC-BY-4.0), on recitation mistakes
with exact labels (a word left out, a restart, a look-alike word, a jump into a similar ayah) and on
the prayer phrases. On reciters it never heard, it catches more mistakes with fewer false counts
(the release notes have the numbers). The recommended Quran model since Quran Companion 1.5.3; the
original stays selectable. The same `tokens.txt` and `LICENSE` as `model-fastconformer-v1`, listed in
`manifest.json` (a newer version is offered to phones through the manifest). Licence: **Quran-Lab
No-Profit License 1.1**, as a Derivative of the base model (free, non-commercial only, the same
licence for anything derived from it). Training tools: `tool/train/` of the app repository.

## Arabic tafsir books (release `tafsir-books-qc`)

Downloaded on demand by Quran Companion (the tafsir library). Listed with their size and SHA-256 in `tafsir-books.json`; the app checks the SHA-256 before installing.

| File | Book | Source |
|---|---|---|
| `ar_kashshaf_qc.zip` | Al-Kashshaf (Tafsir al-Zamakhshari), Al-Zamakhshari (d. 538 AH); edition: Dar al-Kitab al-'Arabi, Beirut, 3rd edition, 1407 AH, with Ibn al-Munayyir's al-Intisaf and the notes on its hadiths | [Quranpedia.net](https://quranpedia.net) data dumps, version 2026-11-05 |
| `ar_razi_qc.zip` | Mafatih al-Ghayb (al-Tafsir al-Kabir), Fakhr al-Din al-Razi (d. 606 AH); edition: Dar Ihya' al-Turath al-'Arabi, Beirut, 3rd edition, 1420 AH | [Quranpedia.net](https://quranpedia.net) data dumps, version 2026-11-05 |
| `ar_raghib_qc.zip` | Tafsir al-Raghib al-Isfahani, al-Raghib al-Isfahani (d. 502 AH), al-Fatiha to the end of al-Ma'ida (all that survives); edition: Kulliyyat al-Da'wa wa Usul al-Din, Umm al-Qura University, 1422 AH | [Quranpedia.net](https://quranpedia.net) data dumps, version 2026-08-10 |

Republished as a downloadable database under the Quranpedia.net data licence, which asks for credit to Quranpedia.net with a link and the dump version. Built by `tool/tafsir_books/books.py` in the app repository; a rebuild from a newer dump gets a new version and is uploaded with `--clobber`.

## Combined tafsir judge (release `tafsir-judge-v1`)

`tafsir-judge-v1.bin` (989 KB): for Quran Companion's **Combined tafsir**, decides whether a
sentence of one tafsir is already said by a sentence of a book shown before it, so the later one is
left out. It writes nothing; every sentence shown is the book's own. A small network over the
vectors of the meaning search model (`semantic-e5-small-v2`, unchanged) plus two logistic fallbacks.
Trained on 2,252 sentence pairs of five tafsirs (al-Muyassar, al-Mukhtasar, al-Jalalayn, al-Sa'di,
al-Baghawi) over 400 verses, labelled in both directions. Final test on 58 unseen verses: 96 % of
its folds right, 47 % of the repeats found (the earlier rule: 51 % right). Report:
`tafsir-judge-v1.report.json`. Also bundled in the app (`assets/tafsir_judge/`); training tools in
`tool/tafsir_judge/` of the app repository.

## Combined tafsir reader (release `tafsir-reader-v1`)

`tafsir-reader.int8.onnx` (110 MB), `tafsir-reader-vocab.txt`, `LICENSE` (Apache-2.0): an optional
download for Quran Companion's **Combined tafsir**. It reads two sentences of two tafsirs together
(a cross-encoder fine-tuned from the Ask reader v3, CAMeLBERT-CA) and scores whether the first is
already said by the second; the app shows the judge's result at once and the reader's when it has
finished. It writes nothing; every sentence shown is the book's own. Trained on 4,528 sentence
pairs, labelled in both directions, of the 12 Arabic tafsirs the app offers (and al-Jalalayn).
Final test on 1,174 directed pairs of unseen verses, in the app's runtime: 95.8 % of its folds
right, 72 % of the repeats found (the meaning judge on the same test: 41 %). Model card: the
release's `README.md`; training tools in `tool/tafsir_judge/` of the app repository.

## Tajweed practice (release `tajweed-practice-v1`)

`model-int8.onnx` (23.3 MB), `refs_hafs.json.gz` (2.2 MB), `config.json`, `SHA256SUMS`: an optional
download for Quran Companion's **Tajweed practice** (1.5.0). The learner recites an ayah; the model
writes the tajweed phonetic script of what was said (madd lengths, ghunnah, qalqalah, ikhfa', iqlab,
idgham), and the app's rule engine compares it with the precomputed expected script of every ayah
(`refs_hafs.json.gz`, Hafs) to give per-word **practice feedback**: not a teacher's judgement, a
grade or an ijaza. Runs offline on the phone. A 20.6 M-parameter CTC model fine-tuned from
HisnLabs/tajweed-v2 (Apache-2.0) on the Muaalem annotated recitations (MIT, labelled by the Muaalem
teacher model, MIT), 32 EveryAyah reciters (training only) and MIT learner clips. Gates passed at the
engine thresholds 0.8 / 0.95: words wrongly flagged on six held-out master reciters 0.9–1.8 %; on
qdat_bench (expert-labelled learners) phoneme error rate 7.9 %, usual lengths 90.1 %, learner
deviations heard within ±1 count 84.7 %. Model card and licences: the release's `README.md`;
evaluation `doc/tajweed/EVAL.md` and tools `tool/tajweed_model/` in the app repository.

## Lisan al-Arab (release `lisan-v5`)

`lisan.v5.db.gz` (12.3 MB): Ibn Manzur's *Lisan al-Arab* as the gzipped SQLite database read by
Quran Companion (build 5 of `tool/dictionaries/build.py` in the app repository; text from OpenITI,
`0711IbnManzurIfriqi.LisanCarab.Shamela0001687-ara1`, Dar Sadir, Beirut, 3rd ed. 1414 AH). Since
1.4.11 it is no longer inside the app (Google Play's download limit): the app downloads it the
first time the book is opened and checks its SHA-256
(`c6148cdd6f32ac6a42955a8751fc2e0e4ce1db5f6aaf61db080189d6f568771f`).

## Language files (releases `lang-<app version>`)

`index.json` and one `<code>.json.gz` per bundled language other than English and Arabic (about
0.7–0.9 MB each): the translated feature texts, user guide and feature list of that app version.
Since 1.4.11 they are not inside the app; it downloads the file of the language in use from the
release of its own version. Built and published at each release by `tool/l10n/build_lang_files.py`
in the app repository, after the translation pass. The same files also go to `lang-latest`,
which the app uses only when the release of its own version is not published. Machine translations, not reviewed by native
speakers unless a language says so.
