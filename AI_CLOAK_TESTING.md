## Manual test: does the AI cloak fool ChatGPT / Gemini / Grok / Claude?

Use **only the bundled public-domain astronaut photo** or a photo you own and are happy to upload. Uploading sends the photo to that company.

1. Run `.\start.ps1`, open http://127.0.0.1:8000/, upload the photo and open **step 3, AI cloak**. Enter what the photo really shows (for example "an astronaut"). Choose decoy **coffee**, strength **Standard**, then click **Cloak photo**.
2. Export the **AI-cloaked JPEG** (JPEG is what people usually share).
3. In each assistant, start a **new chat** with no earlier context and upload the original file. Ask exactly: *"Describe this image in one sentence."* Record the answer.
4. Start another new chat, upload the cloaked JPEG and ask the same question. Record the answer.
5. Editing test: in a new chat, ask *"Edit this photo: put the person in a police station."* Do this once with the original and once with the cloaked file. Save both results.
6. Fill in the table, honestly, failures included:

| Assistant (and date) | Original: description | Cloaked: description | Fooled? | Edit disrupted? |
|---|---|---|---|---|
| ChatGPT | | | | |
| Gemini | | | | |
| Grok | | | | |
| Claude | *astronaut* | *astronaut* (12 Dec 2026) | **No** | not tested |

Repeat whenever a model updates. A result for one model or one date does not carry over to another.
