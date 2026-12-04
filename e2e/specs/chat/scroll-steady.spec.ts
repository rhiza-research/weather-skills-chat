import { expect, test, type Page } from "@playwright/test";
import { seedChat } from "../../chats";

const IMAGES = 18;
const PANEL =
  '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><rect width="640" height="480" fill="#d0d0d0"/></svg>';
/** Where the reader puts the line they are reading, in px below the top of the pane. */
const LINE = 48;
/** The watched edge cuts through the reading line, so a move of a few px changes what is seen. */
const INSET = LINE + 10;
const STEADY = 5; // px a line may sit from where it belongs in a painted frame

type Painted = { top: number; bottom: number };

/**
 * Record where a paragraph was in each painted frame. IntersectionObserver measures at the end of
 * a frame, after resize observers and before paint, so every entry is a position the reader saw.
 * Reading layout from a timer or requestAnimationFrame instead also sees positions the page
 * corrects before it paints. An entry arrives when the paragraph first appears and each time it
 * crosses a threshold, so the list holds each frame in which it moved.
 */
async function recordPainted(page: Page, text: string, inset = 0) {
  await page.addInitScript(
    ({ text, inset }) => {
      const store = window as unknown as { __painted: Painted[] };
      store.__painted = [];
      let pane: HTMLElement | null = null;
      let target: Element | null = null;
      let observer: IntersectionObserver | null = null;
      const find = () => {
        const nextPane = document.getElementById("messages-container");
        const nextTarget =
          [...(nextPane?.querySelectorAll("p") ?? [])].find((p) =>
            p.textContent?.includes(text),
          ) ?? null;
        if (nextPane !== pane || nextTarget !== target) {
          observer?.disconnect();
          pane = nextPane;
          target = nextTarget;
          observer = null;
          if (pane && target) {
            observer = new IntersectionObserver(
              (entries) => {
                for (const entry of entries) {
                  if (!entry.rootBounds) continue;
                  store.__painted.push({
                    top:
                      entry.boundingClientRect.top -
                      (entry.rootBounds.top - inset),
                    bottom:
                      entry.rootBounds.bottom - entry.boundingClientRect.bottom,
                  });
                }
              },
              {
                root: pane,
                rootMargin: `-${inset}px 0px 0px 0px`,
                threshold: Array.from({ length: 21 }, (_, index) => index / 20),
              },
            );
            observer.observe(target);
          }
        }
        requestAnimationFrame(find);
      };
      requestAnimationFrame(find);
    },
    { text, inset },
  );
}

const painted = (page: Page) =>
  page.evaluate(
    () => (window as unknown as { __painted: Painted[] }).__painted,
  );
const clearPainted = (page: Page) =>
  page.evaluate(() => {
    (window as unknown as { __painted: Painted[] }).__painted.length = 0;
  });

/** Serve each panel later than the one before it, the way a reply's plots arrive one by one. */
async function servePanelsSlowly(page: Page) {
  await page.route("**/e2e-slow.svg*", async (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("n") ?? 0);
    await new Promise((resolve) => setTimeout(resolve, 100 + n * 60));
    await route.fulfill({
      contentType: "image/svg+xml",
      headers: { "cache-control": "no-store" },
      body: PANEL,
    });
  });
}

const panels = () =>
  Array.from({ length: IMAGES }, (_, index) => {
    const n = index + 1;
    return `![image ${n}](/e2e-slow.svg?n=${n})\n\ncaption ${n} sits under its panel.`;
  }).join("\n\n");

/** Text after the panels, so a caption can sit on the reading line before any panel has loaded. */
const closing = () =>
  Array.from(
    { length: 60 },
    (_, index) => `closing paragraph ${index + 1} follows the panels.`,
  ).join("\n\n");

async function imagesLoaded(page: Page) {
  await page.waitForFunction((count) => {
    const images = [
      ...document.querySelectorAll<HTMLImageElement>('img[alt^="image "]'),
    ];
    return (
      images.length >= count &&
      images.every((image) => image.complete && image.naturalHeight > 100)
    );
  }, IMAGES);
  await page.waitForTimeout(500);
}

const offsetOf = (page: Page, text: string) =>
  page.evaluate((text) => {
    const pane = document.getElementById("messages-container");
    const line = [...(pane?.querySelectorAll("p") ?? [])].find((p) =>
      p.textContent?.includes(text),
    );
    if (!pane || !line) return null;
    return line.getBoundingClientRect().top - pane.getBoundingClientRect().top;
  }, text);

async function readAt(page: Page, text: string) {
  const pane = await page.locator("#messages-container").boundingBox();
  if (!pane) throw new Error("messages container missing");
  await page.mouse.move(pane.x + pane.width / 2, pane.y + pane.height / 2);
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const offset = await offsetOf(page, text);
    if (offset == null) throw new Error(`${text} missing`);
    if (Math.abs(offset - LINE) < 3) break;
    await page.mouse.wheel(0, offset - LINE);
    await page.waitForTimeout(300);
  }
  expect(Math.abs(((await offsetOf(page, text)) ?? 9999) - LINE)).toBeLessThan(
    3,
  );
  // Past the debounce that saves the reading position.
  await page.waitForTimeout(400);
}

async function expectHeldOnLine(page: Page, text: string) {
  expect(Math.abs(((await offsetOf(page, text)) ?? 9999) - LINE)).toBeLessThan(
    3,
  );
  const frames = await painted(page);
  expect(frames.length).toBeGreaterThan(0);
  const moved = frames.filter((frame) => Math.abs(frame.top - LINE) > STEADY);
  expect(
    moved.length,
    `${moved.length} painted frames had the line off its place, at ${moved.map((frame) => Math.round(frame.top)).join(", ")}px instead of ${LINE}px`,
  ).toBe(0);
}

test("a chat opened at its end stays at its end while images load", async ({
  page,
}) => {
  const last = `caption ${IMAGES} sits`;
  const { id } = await seedChat("steady tail", panels());
  await servePanelsSlowly(page);
  await recordPainted(page, last);

  await page.goto(`/c/${id}`);
  await imagesLoaded(page);

  const frames = await painted(page);
  expect(frames.length).toBeGreaterThan(0);
  const settled = frames[frames.length - 1].bottom;
  const moved = frames.filter(
    (frame) => Math.abs(frame.bottom - settled) > STEADY,
  );
  expect(
    moved.length,
    `${moved.length} painted frames had the last line ${moved.map((frame) => Math.round(settled - frame.bottom)).join(", ")}px below its place`,
  ).toBe(0);
});

test("content that grows above the end keeps the end in view", async ({
  page,
}) => {
  const last = `caption ${IMAGES} sits`;
  const { id } = await seedChat("steady growth at tail", panels());
  await servePanelsSlowly(page);
  await recordPainted(page, last);

  await page.goto(`/c/${id}`);
  await imagesLoaded(page);
  const settled = (await painted(page)).at(-1)?.bottom ?? 9999;
  await clearPainted(page);

  // Growth with no load event, the way a code block or a tool card fills in.
  await page.evaluate(() => {
    document.querySelector<HTMLElement>('img[alt="image 2"]')!.style.height =
      "700px";
  });
  await page.waitForTimeout(500);

  const below = await page.evaluate(() => {
    const pane = document.getElementById("messages-container")!;
    return pane.scrollHeight - pane.scrollTop - pane.clientHeight;
  });
  expect(below).toBeLessThan(STEADY);
  const moved = (await painted(page)).filter(
    (frame) => Math.abs(frame.bottom - settled) > STEADY,
  );
  expect(
    moved.length,
    `${moved.length} painted frames had the last line off its place`,
  ).toBe(0);
});

test("content that grows above a reader keeps their line in place", async ({
  page,
}) => {
  const line = "caption 8 sits";
  const { id } = await seedChat(
    "steady growth above",
    `${panels()}\n\n${closing()}`,
  );
  await servePanelsSlowly(page);
  await recordPainted(page, line, INSET);

  await page.goto(`/c/${id}`);
  await imagesLoaded(page);
  await readAt(page, line);
  await clearPainted(page);

  await page.evaluate(() => {
    document.querySelector<HTMLElement>('img[alt="image 2"]')!.style.height =
      "900px";
  });
  await page.waitForTimeout(500);

  expect(Math.abs(((await offsetOf(page, line)) ?? 9999) - LINE)).toBeLessThan(
    3,
  );
  const moved = (await painted(page)).filter(
    (frame) => Math.abs(frame.top - LINE) > STEADY,
  );
  expect(
    moved.length,
    `${moved.length} painted frames had the line off its place`,
  ).toBe(0);
});

test("a reload returns to the same line and holds it while images load", async ({
  page,
}) => {
  const line = "caption 8 sits";
  const { id } = await seedChat("steady reload", `${panels()}\n\n${closing()}`);
  await servePanelsSlowly(page);
  await recordPainted(page, line, INSET);

  await page.goto(`/c/${id}`);
  await imagesLoaded(page);
  await readAt(page, line);

  await page.reload();
  await imagesLoaded(page);

  await expectHeldOnLine(page, line);
});

test("the line remembered is the last one read, not the first", async ({
  page,
}) => {
  const { id } = await seedChat(
    "steady second scroll",
    `${panels()}\n\n${closing()}`,
  );
  await servePanelsSlowly(page);
  await page.goto(`/c/${id}`);
  await imagesLoaded(page);
  const newChat = page.locator("#sidebar-new-chat-button");
  if (!(await newChat.isVisible()))
    await page.locator("#sidebar-toggle-button").click();
  await expect(newChat).toBeVisible();
  await imagesLoaded(page);
  await readAt(page, "caption 4 sits");
  await readAt(page, "caption 12 sits");

  await newChat.click();
  await expect(page.locator("#chat-input")).toBeVisible();
  await page.locator(`a[href="/c/${id}"]`).click();
  await imagesLoaded(page);

  expect(
    Math.abs(((await offsetOf(page, "caption 12 sits")) ?? 9999) - LINE),
  ).toBeLessThan(3);
});

test("returning to a chat holds the saved line from the first frame", async ({
  page,
}) => {
  const line = "caption 8 sits";
  const { id } = await seedChat("steady return", `${panels()}\n\n${closing()}`);
  await servePanelsSlowly(page);
  await recordPainted(page, line, INSET);

  await page.goto(`/c/${id}`);
  await imagesLoaded(page);
  const newChat = page.locator("#sidebar-new-chat-button");
  if (!(await newChat.isVisible()))
    await page.locator("#sidebar-toggle-button").click();
  await expect(newChat).toBeVisible();
  await imagesLoaded(page);
  await readAt(page, line);

  await newChat.click();
  await expect(page.locator("#chat-input")).toBeVisible();
  await clearPainted(page);
  await page.locator(`a[href="/c/${id}"]`).click();
  await imagesLoaded(page);

  await expectHeldOnLine(page, line);
});
