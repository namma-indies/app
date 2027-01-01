package org.nammaindies.app;

import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.util.Base64;
import androidx.core.content.FileProvider;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;

/**
 * Hands a picture made in the app to the phone's share sheet (#93). The web side
 * (sharePicture.ts) sends a JPEG as base64 and a file name. Android's WebView has no
 * navigator.share, so this is the only way out of the app.
 *
 * The file stays in the cache until the next picture replaces it: the app it was sent
 * to may still be reading it long after the sheet closes.
 */
@CapacitorPlugin(name = "SharePicture")
public class SharePicturePlugin extends Plugin {
    @PluginMethod
    public void share(PluginCall call) {
        String data = call.getString("data");
        if (data == null) {
            call.reject("No picture to share");
            return;
        }
        try {
            File folder = new File(getContext().getCacheDir(), "shared");
            if (!folder.isDirectory() && !folder.mkdirs()) throw new IOException("no cache folder");
            File[] old = folder.listFiles();
            if (old != null) for (File f : old) f.delete();
            // Only the last part, so a name can never point outside the folder.
            File file = new File(folder, new File(call.getString("name", "picture.jpg")).getName());
            try (FileOutputStream out = new FileOutputStream(file)) {
                out.write(Base64.decode(data, Base64.DEFAULT));
            }
            Uri uri = FileProvider.getUriForFile(getContext(), getContext().getPackageName() + ".fileprovider", file);
            Intent send = new Intent(Intent.ACTION_SEND);
            send.setType("image/jpeg");
            send.putExtra(Intent.EXTRA_STREAM, uri);
            send.setClipData(ClipData.newRawUri(null, uri));
            send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            getActivity().startActivity(Intent.createChooser(send, null));
            // Android does not say whether anything was picked.
            JSObject result = new JSObject();
            result.put("shared", true);
            call.resolve(result);
        } catch (IOException | RuntimeException error) {
            call.reject("Could not share the picture: " + error.getMessage());
        }
    }
}
