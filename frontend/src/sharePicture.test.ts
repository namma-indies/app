// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

const native = vi.hoisted(() => ({ on: false, share: vi.fn() }));
vi.mock("@capacitor/core", () => ({
  Capacitor: { isNativePlatform: () => native.on },
  registerPlugin: () => ({ share: native.share }),
}));
import { sharePicture } from "./sharePicture";

const picture = new Blob(["abc"], { type: "image/jpeg" });
function browser(share?: (d: ShareData) => Promise<void>) {
  Object.assign(navigator, { share, canShare: share && (() => true) });
}
afterEach(() => { native.on = false; native.share.mockReset(); browser(); vi.restoreAllMocks(); });

describe("sharePicture", () => {
  it("hands the apps the picture itself, under a name that says nothing", async () => {
    native.on = true;
    native.share.mockResolvedValueOnce({ shared: true }).mockResolvedValueOnce({ shared: false });
    expect(await sharePicture(picture)).toBe("shared");
    expect(native.share).toHaveBeenCalledWith({ data: "YWJj", name: "namma-indies.jpg" });
    expect(await sharePicture(picture)).toBe("cancelled");
  });

  it("shares one file and no text from a phone's browser", async () => {
    const share = vi.fn().mockResolvedValue(undefined);
    browser(share);
    expect(await sharePicture(picture)).toBe("shared");
    const sent = share.mock.calls[0][0];
    expect(Object.keys(sent)).toEqual(["files"]);
    expect(sent.files[0].name).toBe("namma-indies.jpg");
  });

  it("treats backing out as nothing wrong, and anything else as a failure", async () => {
    browser(() => Promise.reject(new DOMException("", "AbortError")));
    expect(await sharePicture(picture)).toBe("cancelled");
    browser(() => Promise.reject(new DOMException("", "NotAllowedError")));
    await expect(sharePicture(picture)).rejects.toThrow();
  });

  it("downloads it where there is no share sheet", async () => {
    Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    expect(await sharePicture(picture)).toBe("saved");
    expect(click).toHaveBeenCalled();
  });
});
