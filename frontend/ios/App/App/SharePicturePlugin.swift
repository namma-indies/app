import Foundation
import Capacitor
import UIKit

/**
 * Hands a picture made in the app to the phone's share sheet (#93): WhatsApp, Messages,
 * save to Photos. The web side (sharePicture.ts) sends a JPEG as base64 and a file name.
 *
 * Answers once the sheet closes, with whether the picture went anywhere.
 */
@objc(SharePicturePlugin)
public class SharePicturePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SharePicturePlugin"
    public let jsName = "SharePicture"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "share", returnType: CAPPluginReturnPromise),
    ]

    @objc func share(_ call: CAPPluginCall) {
        guard let base64 = call.getString("data"), let data = Data(base64Encoded: base64) else {
            call.reject("No picture to share")
            return
        }
        // Only the last part, so a name can never point outside the folder.
        let name = ((call.getString("name") ?? "picture.jpg") as NSString).lastPathComponent
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(name)
        do {
            try data.write(to: file, options: .atomic)
        } catch {
            call.reject("Could not prepare the picture: \(error.localizedDescription)")
            return
        }
        DispatchQueue.main.async {
            guard let screen = self.bridge?.viewController else {
                call.reject("Nowhere to show the share sheet")
                return
            }
            let sheet = UIActivityViewController(activityItems: [file], applicationActivities: nil)
            sheet.completionWithItemsHandler = { _, completed, _, _ in
                try? FileManager.default.removeItem(at: file)
                call.resolve(["shared": completed])
            }
            // An iPad shows the sheet as a popover, and crashes without somewhere to point it.
            if let popover = sheet.popoverPresentationController {
                popover.sourceView = screen.view
                popover.sourceRect = CGRect(x: screen.view.bounds.midX, y: screen.view.bounds.midY, width: 0, height: 0)
                popover.permittedArrowDirections = []
            }
            screen.present(sheet, animated: true)
        }
    }
}
