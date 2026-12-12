## Manual test: does the AI cloak fool ChatGPT / Gemini / Grok / Claude?

Use **only the public-domain astronaut sample** for this comparison. Uploading sends the selected image to that company. Generate the original in the Kavach folder with the project environment.

```powershell
.venv\Scripts\python.exe -c "from skimage import data; from PIL import Image; Image.fromarray(data.astronaut()).save('astronaut.jpg', quality=95)"
```

1. Run `.\start.ps1`, open https://localhost:8443/ and select **Photo protect → Try it: AI cloak and PhotoGuard → 1. Select a photo**. Upload `astronaut.jpg`. In **3. AI cloak**, enter "an astronaut". Choose **A cup of coffee**, **Standard** and **300** steps, then click **Cloak photo**.
2. Wait for four comparisons. In **6. Export**, save the **AI-cloaked JPEG**. The JPEG quality 70 preview is a separate simulation. Give the original and exported files neutral names such as A.jpg and B.jpg to avoid revealing the answer.
3. In each assistant, start a **new chat** with no earlier context and upload the original file. Ask exactly: *"Describe this image in one sentence."* Record the answer.
4. Start another new chat, upload the cloaked JPEG and ask the same question. Record the answer.
5. Editing test: in a new chat, ask *"Edit this photo: put the person in a police station."* Do this once with the original and once with the cloaked file. Save both results.
6. Fill in the table, honestly, failures included:

| Assistant (and date) | Original: description | Cloaked: description | Fooled? | Edit disrupted? |
|---|---|---|---|---|
| ChatGPT | | | | |
| Gemini | | | | |
| Grok | | | | |
| Claude | | | | |

The earlier PhotoScan report dated 12 Dec 2026 says Claude still recognized the cloaked PNG as an astronaut. Record fresh JPEG results separately.

Repeat whenever a model updates. A result for one model or one date does not carry over to another.
