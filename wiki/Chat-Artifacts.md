# Chat Artifacts

Every saved chat has its own space for files, called its artifacts. When the model runs a skill from [[Skill Packs]], the skill reads and writes files and folders there — including nested folders, and including folders created outside the skill (for example with `create_folder`): downloaded data, processed datasets, and plots. Users browse these files next to the chat, view them, and download them, and the chat's owner can upload files of their own.

Each chat also has an intermediate results folder, where skills leave data for the next step of a pipeline.

## What users see

The files open in a panel beside the chat. Once closed, it stays closed in that browser, on every chat and after reloading the page, until it is opened again. Dragging its edge resizes it, up to a little under half the window. When the window gets narrow, the panel closes the way the chat sidebar does; opening it then slides it over the chat, and clicking outside it or pressing Escape closes it. Widening the window puts it back beside the chat. On a phone the panel covers the whole screen.

The file list shows every file and folder in the chat. Some kinds of entries are recognized:

- Images, which can be viewed in place. In a reply and in the panel, a PNG, JPEG, or WebP image shows a smaller AVIF copy once the server has made it, in browsers that support AVIF. Full screen, Download, and Copy link use the original. An image from the chat's files in a reply loads as it scrolls into view, and holds its place with a plain box until then. An image from the chat's files in a reply shows a button on hover that opens it in the panel and highlights it in the list.
- HTML pages, such as interactive Plotly figures, which open in the side panel and full screen, where the user can zoom and hover. They run in a sandbox: the page cannot read the user's login or act in the chat as them. A Plotly figure saved with `include_plotlyjs='cdn'` is a few kilobytes and loads plotly.js from Plotly's CDN in the user's browser. In a reply, a markdown link to an HTML file, such as `[SST](plots/sst.html)`, opens it full screen, and image syntax, such as `![SST](plots/sst.html)`, shows it in the message.
- Zarr stores, the gridded datasets most weather skills read and write. A Zarr store is shown as one entry, not as the folders inside it.

Each file in the list has icon buttons beside its name: Open and Copy link for images and HTML pages, Copy code to open in Python for Zarr stores (see [Reading a chat's files from scripts](#reading-a-chats-files-from-scripts)), and Download for every file, folder, and Zarr store. Hovering over an icon names it. Copy link copies an address that opens the file in a browser tab for anyone signed in who can read the chat's files. Opening a copied link that is malformed, whose file, chat, or share link no longer exists, or that the signed-in person cannot read, shows a message saying the item does not exist and goes to the home page. A dead link copied from a share link does the same for someone not signed in, ending on the sign-in page. Opening a copied chat link without being signed in asks the person to sign in and then opens the file.

A long name is cut short in the list; hovering over it shows the full name. The name of the open file is shown in full above the list.

Clicking a Zarr store's name opens it on a map at the top of the panel. The map draws each latitude-longitude variable in the store, with a slider for every other dimension, such as time, and the value under the pointer. A play button steps through the first slider and loops, at a speed chosen beside it. Stores saved at several resolutions load finer data as the map zooms in. The full-screen button shows the map across the window; Escape closes it. Stores in Zarr format 2 or 3 open; one without a latitude-longitude grid, such as station data, shows a message instead. The map is off until a platform admin or manager allows it for the organization, with **Allow Zarr map** (see [[Organizations]]). Share links do not open it.

Images, Zarr stores, and HTML pages (such as Plotly figures) made by skills carry their provenance: the skills, versions, and arguments that produced them. The file list shows the chain of skill names under each entry at the top level of the chat's files, and under any other entry once its provenance has been opened. Every PNG and GIF image, HTML page, and Zarr store has a stamp button, the ring and star that skills draw on their figures. Pressing the stamp, or the chain of names, opens the provenance at the top of the panel in place of the file preview; closing it, or opening a file, puts the preview back. An image or page shown in the conversation with `display_image` (see [[Built-in Tools]]) has a **Provenance** line below it that opens the same view.

The provenance shows first as a graph, read left to right: the data each step started from on the left, the file itself on the right, and a line for every step's output used by a later step. Colors are pale tints of the weather-skills plots' palette along the pipeline: data fetches beige, steps green, steps that combine inputs blue, plots lavender, and the file itself slate, and every fetch sits in the first column. A straight run of steps can be folded into one **+ N steps** node; it starts folded when the whole graph does not fit. Clicking it unfolds it, the **−** before an unfolded run folds it again, and **Expand all** / **Collapse all** does every run. Hovering or focusing a step shows its version and arguments; clicking it keeps them open until the step is clicked again or the user clicks elsewhere. Hovering a folded run shows the names of its steps; their arguments show once it is unfolded. Hovering the file shows its full name, which a long name's node cuts short. The scroll wheel zooms and dragging pans; below an image in the conversation, a graph that fits whole does not zoom, so the wheel scrolls the chat. The home button returns to the starting view. **Text** switches to the same provenance as a list of steps, each opening to its version, arguments, and inputs, with the steps each input came from, and **Graph** switches back. The full-screen button shows either view across the whole window, where a graph smaller than the window opens enlarged to fill it, up to twice its size; Escape closes it. A graph too large or too deep to draw shows a message, and its Text view still lists every step.

## Downloading and uploading

- Users can download one file, or select several files and folders and download them as one `tar.gz` or `zip` archive. A folder or Zarr store is downloaded as a zip of it. A zip holds each item under its own name, not the folders above it, so a Zarr store downloaded or emailed as a zip can be uploaded to another chat as it is; selected items that share a name keep their folders. Zips have no size limit and are built while they download, at low priority, so a large one does not slow the chat. Zip downloads running at the same time share the read speed, and when many are running a new one waits for one to finish before it starts. Before a download over 1 GB, the browser shows its size and asks to confirm. Folders are sized with JuiceFS where it is available; without it, a folder with many files cannot be sized, and the browser asks to confirm without a size.
- The chat's owner can upload a single file. It replaces an existing file with the same name. Archives such as `.zip`, `.7z`, `.rar` and `.tar.gz` are refused with a message to unzip them and upload the files inside, since no skill can open them; a zipped Zarr store (`.zarr.zip`) is accepted. Files and folders the chat server creates or uploads stay writable by skills.
- Results that code run in the browser copies back into the chat (see [[Built-in Tools]]) can only be written inside the chat's files, and lose any provenance in their PNG images and Zarr stores.
- Dropping a file or image onto the chat bar attaches it to the next message. It appears in the bar while it is prepared. Sending the message copies it into that chat's files. The model is told the path; that line is not shown in the chat. The model does not see the contents until it asks to read that path with `read_artifact` on [[Built-in Tools]], and the user approves, unless the chat allows the agent to read files.

`tar.gz` archive downloads have a size limit, and so do the files copied into and out of code run in the browser on [[Built-in Tools]]. Without JuiceFS, a folder with many files counts as over these limits.

Anyone who can read a chat can list and download its files. Only the chat's owner can add or change them. Who can read a chat is described on [[Organizations]].

## Reading a chat's files from scripts

A script can read a chat's files over HTTP with an API key from **Settings > Account**, the same way it would read from a plain web file server. Requesting a folder lists what is in it, a missing file is reported as not found, and a script can read part of a file without downloading all of it. Every file is sent as a download, never shown as a page. Names starting with a dot at the top of a chat's files belong to the sandbox and are not served; dot-names further down, such as those inside a Zarr store, are.

A key can read the files of any chat its owner can read. When someone loses access to a chat or deletes their key, a script that is already reading the chat's files can keep reading for up to a minute.

**Copy code to open in Python**, an icon button on each Zarr store in a chat's file list, copies Python code that opens the store with xarray over HTTP. The user pastes in their API key, and the code reads only the parts of the store the script uses. It needs the `xarray`, `zarr`, `fsspec` and `aiohttp` Python packages. The button is not shown on share links.

API keys are on unless an admin turns off `ENABLE_API_KEY`. When an admin limits API keys to a list of endpoints (`ENABLE_API_KEY_ENDPOINT_RESTRICTIONS` and `API_KEY_ALLOWED_ENDPOINTS`), the list must include `/api/v1/chats` for this to work.

## Copying, sharing, and deleting chats

Cloning a chat, from the chat or from a share link, copies its files into the new chat. The new chat opens at once while its files are copied in. Until the copy is done, its file list shows **Artifact copy in progress...**, and sending a message and uploading files are blocked. When it is done, all the copied files show at once. Deleting a chat deletes its files.

Files are copied with JuiceFS's copy-on-write clone when `ARTIFACTS_DIR` is on a JuiceFS mount, which the Helm chart sets when its JuiceFS volume (`sandbox.juicefs`) is on. A chat with tens of thousands of files, such as large zarr stores, takes up to about half a minute. Where that clone is not available or fails, a small chat is copied the ordinary way and a larger chat's copy fails. A copy that runs too long also fails. A chat whose copy failed shows **Artifact copy failed, please try again** at the top of its file list.

Deleting a chat or a share link moves its files out of use at once, into the `.trash` folder in `ARTIFACTS_DIR`, where an operator can restore them for a week. After that the hourly cleanup deletes them, with JuiceFS where it is available; without it, only a small chat's or link's files are deleted and a larger one's stay in the trash.

**New chat with these artifacts**, next to **Upload** at the top of the file list, opens an empty chat that gets a copy of the chat's files and uses the same model. Anyone who can read the chat can use it; the new chat is private to them, in the same organization, like a clone, and its files are copied in the same way. With every message, the model in the new chat is told how many files it starts with, the name of the chat they came from, and every file and folder, with the skills that made the first files, and is asked to explore them before downloading anything again. When the chat has no files, the note names the chat it came from and says there are no files. The new chat opens as a chat, with the message box at the bottom and no welcome screen. Its top shows the same note, collapsed under **The chat was started with the following notes as context:**. Changes in either chat do not affect the other's files.

Each share link keeps its own copy of the chat's files as they were when the link was made. Anyone who can open the link can browse, preview, and download that copy, but no one can add to or change it, and cloning from the link copies it. See [[Share Links]].

## Settings

| Env var | Default | Effect |
|-|-|-|
| `ARTIFACTS_DIR` | `<DATA_DIR>/artifacts` | Where every chat's files are stored, one folder per chat |
