import type { Loaded } from "./useSatelliteCompare";

export interface Picture {
  url: string;
  /** Share of the picture that the satellite really saw, 0 to 1. The rest is transparent. */
  seenShare: number;
}

const SAMPLE_PX = 64;

const FAILED_TEXT: Record<number, string> = {
  503: "Copernicus cannot make this image now. Try again later.",
};

/** A pass can be in the catalogue without a picture at this spot. That must not look like an empty sea. */
async function measureSeenShare(blob: Blob): Promise<number> {
  const bitmap = await createImageBitmap(blob);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = SAMPLE_PX;
  const context = canvas.getContext("2d");
  if (!context) return 1;
  context.drawImage(bitmap, 0, 0, SAMPLE_PX, SAMPLE_PX);
  bitmap.close();
  const { data: pixels } = context.getImageData(0, 0, SAMPLE_PX, SAMPLE_PX);
  let seen = 0;
  for (let alpha = 3; alpha < pixels.length; alpha += 4) if (pixels[alpha] > 0) seen += 1;
  return seen / (SAMPLE_PX * SAMPLE_PX);
}

export async function loadPicture(imageUrl: string, signal: AbortSignal): Promise<Loaded<Picture>> {
  try {
    const response = await fetch(imageUrl, { signal });
    if (response.status === 429) {
      const { detail } = await response.json();
      return { status: "failed", reason: `${detail} This saves our Copernicus quota. Images opened before still work.` };
    }
    if (!response.ok) {
      return { status: "failed", reason: FAILED_TEXT[response.status] ?? "Could not load this image." };
    }
    const blob = await response.blob();
    const seenShare = await measureSeenShare(blob);
    return { status: "ready", value: { url: URL.createObjectURL(blob), seenShare } };
  } catch {
    return { status: "failed", reason: "Could not load this image." };
  }
}
