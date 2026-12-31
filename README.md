# Bin There

**Storage bins with QR labels, inside Home Assistant.** Know what is in every bin in the house without opening it.

Give each bin a number, a name, a place and a photo. Print a label with a QR code and stick it on the bin.
Anyone in the family can scan the label with their phone and see what is inside, right in the Home Assistant app.

| All your bins | One bin | Print the labels |
|---|---|---|
| ![The list of bins](docs/screenshots/list.png) | ![One bin with its photo and what is inside](docs/screenshots/bin.png) | ![The print labels screen](docs/screenshots/labels.png) |

## What it does

- A **Bin There** page in the Home Assistant sidebar, made for phones. You can give it your own name.
- Each bin has a number, a name, a place, a list of what is in it and up to 6 photos.
- Search across every bin: type "tape" and see which bin it is in.
- **Print labels** with a QR code, 10 to a page, on plain paper or on sticker sheets.
- Scan a label with the phone camera and the Home Assistant app opens on that bin.
- Optional: an AI looks at the photo and fills in the name and the list for you.
- **Backup**: one button saves every bin and photo as one file, and the same screen puts such a file back.
- Everything is kept on your own Home Assistant. Nothing is sent anywhere unless you switch the AI part on.

## What you need

- Home Assistant 2026.3 or newer.
- The Home Assistant app on the phones that scan the labels.
- For printing from Home Assistant: a network printer that speaks IPP (most printers made after about 2012).
  Without one you can still print from your phone or computer.
- For names from photos (optional): an AI that can read pictures, see below.

## Install

### Home Assistant 2026.11 or newer: the Marketplace

1. Go to **Settings > Marketplace**.
2. Search for **Bin There** and press **Install**.
3. Restart Home Assistant.

After that, new versions show up in Home Assistant as an update.

### Older Home Assistant: HACS

1. Open HACS.
2. Search for **Bin There** and press **Download**.
3. Restart Home Assistant.

### By hand

1. Copy the folder `custom_components/storage_bins` into the `custom_components` folder of your Home Assistant.
2. Restart Home Assistant.

## Set it up

1. Go to **Settings > Devices & services > Add integration** and pick **Bin There**.
2. Answer the questions on the screen:
   - **Who may not use it**: people you pick here do not see the bins.
   - **Names from photos**: off, an AI you already have in Home Assistant, or your own Ollama server.
   - **Printer**: none, a printer Home Assistant already knows, or the address of a printer.
   - **Paper**: Letter or A4. It is picked for your country, change it if it is wrong.
   - **Name in the sidebar**: what your family will see, for example "Our bins". Leave it as it is for "Bin There".
3. **Bin There** shows up in the sidebar.

You can change every answer later: **Settings > Devices & services > Bin There > Configure**.

## Printing labels

Open the page, press **Print labels** and pick the bins.

| Way to print | How |
|---|---|
| On the house printer | Home Assistant sends the page to the printer. It asks the printer which kind of file it takes (JPEG, PWG raster or PDF) and sends that. |
| From this phone or computer | The normal print window of your phone or computer opens. |

Sticker sheets that fit (tick **Sticker sheets** before printing):

| Paper | Sticker size | Sheets |
|---|---|---|
| Letter | 2 × 4 inch, 10 to a sheet | Avery 5163, Avery 8163 and look-alikes |
| A4 | 99.1 × 57 mm, 10 to a sheet | Avery L7173 and look-alikes |

Tip: print one page on plain paper first and hold it over a sticker sheet against a window.
If the boxes line up, print on the stickers.

## Names from photos (optional)

Take a photo of what is in the bin and the AI suggests a name and a list of things. You can change both before saving.

| Choice | What it uses |
|---|---|
| An AI that is set up in Home Assistant | Any AI integration that offers an "AI Task" that takes pictures, for example Google Gemini, OpenAI, Anthropic, Ollama or Home Assistant Link (called Home Assistant Cloud before 2026.12). |
| My Ollama server | An Ollama server on your network with a model that can read pictures, for example `gemma3:4b`. |

**Where the photo goes:** with an AI on the internet, the photo leaves your home and goes to that company.
With an AI on your own network, it stays at home. With the AI part switched off, photos never leave Home Assistant.

## Backup

An administrator sees a **Backup** link at the top of the list.

- **Download backup** gives one zip file with every bin and every photo. Inside it is also `list.txt`,
  a plain list of all bins that you can open and print.
- **Put a backup back** takes such a file. It replaces every bin and photo that is there now, after asking once.
  Use it when you move to a new Home Assistant, or to undo a mistake.

Keep the file somewhere other than Home Assistant. Home Assistant's own backups also hold the bins and photos;
this file is for when you want only the bins, or want to read the list without Home Assistant.

## Good to know

- **Who can see the bins.** People on the "may not use it" list are refused by the page and by everything behind it.
  Home Assistant itself has no fine-grained permissions, so do not treat this as a lock for secrets.
- **Photos in the media system.** To hand a photo to an AI, the add-on is listed in Home Assistant's media browser
  as "Bin There". It shows no photos there.
- **Limits.** 500 bins, 6 photos per bin, 4 MB per photo, 30 printed pages in ten minutes, a backup file of up to 2 GB.
- **Language.** English only for now.
- **Old settings lines.** If you used an early version with `storage_bins:` lines in `configuration.yaml`,
  they are taken over once, and the page keeps its old name in the sidebar. Home Assistant then tells you that you can remove them.

## Tested, and not tested yet

Tested by the automatic checks that come with it (folder `tests`): the rules, the pages in a real browser,
and a real Home Assistant with stand-in printers and stand-in AIs.

Tried on real hardware: an HP OfficeJet Pro (JPEG), Letter paper, plain paper. The QR codes scan.

Not tried on real hardware yet: printers that only take PWG raster or PDF, A4 sticker sheets,
the AI integrations other than Ollama, and downloading a backup inside the phone apps (it is tested in a browser). If something does not work for you, please open an issue.

## Questions and problems

Open an issue on this page. Say which Home Assistant version and which printer you have.

## Licence

MIT. See [LICENSE](LICENSE).
