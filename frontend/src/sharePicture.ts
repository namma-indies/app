import { Capacitor, registerPlugin } from "@capacitor/core";

/** Hand a picture to the phone: the share sheet in the apps and on phone
 * browsers, a download where there is no share sheet (most desktops). */

interface SharePicturePlugin {
  share(options: { data: string; name: string }): Promise<{ shared: boolean }>;
}
let plugin: SharePicturePlugin | null = null;
const bridge = () => (plugin ??= registerPlugin<SharePicturePlugin>("SharePicture"));

/** Says nothing about the dog: a file name travels with the file. */
const FILE_NAME = "namma-indies.jpg";

function base64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve((reader.result as string).split(",")[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

/** "shared", "saved" (downloaded instead), or "cancelled" when they backed out. */
export async function sharePicture(picture: Blob): Promise<"shared" | "saved" | "cancelled"> {
  if (Capacitor.isNativePlatform()) {
    const { shared } = await bridge().share({ data: await base64(picture), name: FILE_NAME });
    return shared ? "shared" : "cancelled";
  }
  const file = new File([picture], FILE_NAME, { type: "image/jpeg" });
  if (navigator.canShare?.({ files: [file] })) {
    try {
      // The picture alone: beside a caption, some apps drop one or the other.
      await navigator.share({ files: [file] });
      return "shared";
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return "cancelled";
      throw err;
    }
  }
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = FILE_NAME;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return "saved";
}
