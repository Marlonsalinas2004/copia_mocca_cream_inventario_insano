package ec.moccacream.caja;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.print.PrintAttributes;
import android.print.PrintManager;
import android.util.Log;
import android.view.Gravity;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.Collections;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

public final class MainActivity extends Activity {
    private static final int SAVE_DOCUMENT = 1;
    private static final int SELECT_PHOTO = 2;
    private static final int PORT = 8765;
    private static final String HOST = "127.0.0.1";
    private static final String URL = "http://" + HOST + ":" + PORT + "/";
    private static final String BACKUP_PATH = "/ajustes/respaldo/";
    private static String serverToken;
    private WebView webView;
    private String downloadUrl;
    private ValueCallback<Uri[]> photoSelection;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (savedInstanceState != null) {
            downloadUrl = savedInstanceState.getString("downloadUrl");
        }
        showMessage(R.string.starting);
        Context context = getApplicationContext();
        new Thread(() -> {
            try {
                String token = startServer(context);
                runOnUiThread(() -> {
                    if (!isDestroyed()) {
                        openCaja(token);
                    }
                });
            } catch (RuntimeException error) {
                Log.e("MoccaCream", "No se pudo iniciar la caja local", error);
                runOnUiThread(() -> {
                    if (!isDestroyed()) {
                        showMessage(R.string.startup_error);
                    }
                });
            }
        }, "MoccaCream-startup").start();
    }

    private static synchronized String startServer(Context context) {
        if (serverToken != null) {
            return serverToken;
        }
        SharedPreferences prefs = context.getSharedPreferences("caja", MODE_PRIVATE);
        String token = prefs.getString("token", null);
        if (token == null) {
            byte[] random = new byte[32];
            new SecureRandom().nextBytes(random);
            StringBuilder hex = new StringBuilder(random.length * 2);
            for (byte value : random) {
                hex.append(Character.forDigit((value >>> 4) & 15, 16));
                hex.append(Character.forDigit(value & 15, 16));
            }
            token = hex.toString();
            if (!prefs.edit().putString("token", token).commit()) {
                throw new IllegalStateException("No se pudo guardar la configuración local");
            }
        }
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(context));
        }
        Python.getInstance().getModule("caja_android").callAttr(
                "start", context.getFilesDir().getAbsolutePath(), PORT, token);
        serverToken = token;
        return token;
    }

    private void openCaja(String token) {
        webView = new WebView(this);
        webView.getSettings().setJavaScriptEnabled(true);
        webView.getSettings().setDomStorageEnabled(true);
        webView.getSettings().setAllowFileAccess(false);
        webView.getSettings().setAllowContentAccess(false);
        webView.addJavascriptInterface(new ReceiptPrinter(), "MoccaCreamAndroid");
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (photoSelection != null) {
                    photoSelection.onReceiveValue(null);
                }
                photoSelection = callback;
                Intent picker = new Intent(Intent.ACTION_GET_CONTENT)
                        .addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("image/*")
                        .putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"image/jpeg", "image/png", "image/webp"});
                try {
                    startActivityForResult(picker, SELECT_PHOTO);
                } catch (ActivityNotFoundException error) {
                    photoSelection = null;
                    callback.onReceiveValue(null);
                }
                return true;
            }
        });
        webView.setDownloadListener((url, userAgent, disposition, mimeType, length) -> {
            Uri uri = Uri.parse(url);
            String type = documentType(uri);
            if (type != null) {
                chooseDocument(url, type, URLUtil.guessFileName(url, disposition, type));
            }
        });
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (!isLocal(uri)) {
                    return true;
                }
                if (request.isForMainFrame() && BACKUP_PATH.equals(uri.getPath())) {
                    SimpleDateFormat date = new SimpleDateFormat("yyyy-MM-dd_HH-mm-ss", Locale.ROOT);
                    date.setTimeZone(TimeZone.getTimeZone("America/Guayaquil"));
                    chooseDocument(uri.toString(), documentType(uri), "MoccaCream-respaldo-" + date.format(new Date()) + ".zip");
                    return true;
                }
                return false;
            }

            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                if (isLocal(request.getUrl())) {
                    return null;
                }
                return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
                        Collections.emptyMap(), null);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (isReceipt(Uri.parse(url))) {
                    view.evaluateJavascript("window.print = () => MoccaCreamAndroid.printReceipt()", null);
                }
            }
        });
        setContentView(webView);

        CookieManager cookies = CookieManager.getInstance();
        cookies.setCookie(URL, "moccacream_app=" + token + "; Path=/; HttpOnly; SameSite=Strict", saved -> {
            if (isDestroyed()) {
                return;
            }
            if (saved) {
                webView.loadUrl(URL);
            } else {
                showMessage(R.string.startup_error);
            }
        });
    }

    private static boolean isLocal(Uri uri) {
        return "http".equals(uri.getScheme()) && HOST.equals(uri.getHost()) && uri.getPort() == PORT;
    }

    private static boolean isReceipt(Uri uri) {
        String path = uri.getPath();
        return isLocal(uri) && path != null && path.startsWith("/ride/");
    }

    private static String documentType(Uri uri) {
        String path = uri.getPath();
        if (!isLocal(uri) || path == null) {
            return null;
        }
        if ("/ajustes/respaldo-anterior/".equals(path)) {
            return "application/vnd.sqlite3";
        }
        if (BACKUP_PATH.equals(path)) {
            return "application/zip";
        }
        if (path.startsWith("/gestion/comprobantes/") && path.endsWith("/xml/")) {
            return "application/xml";
        }
        return null;
    }

    private void chooseDocument(String url, String type, String filename) {
        downloadUrl = url;
        Intent picker = new Intent(Intent.ACTION_CREATE_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType(type)
                .putExtra(Intent.EXTRA_TITLE, filename);
        startActivityForResult(picker, SAVE_DOCUMENT);
    }

    private void showMessage(int text) {
        TextView message = new TextView(this);
        message.setGravity(Gravity.CENTER);
        message.setPadding(24, 24, 24, 24);
        message.setText(text);
        setContentView(message);
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putString("downloadUrl", downloadUrl);
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == SELECT_PHOTO) {
            ValueCallback<Uri[]> callback = photoSelection;
            photoSelection = null;
            if (callback != null) {
                Uri photo = result == RESULT_OK && data != null ? data.getData() : null;
                callback.onReceiveValue(photo != null && "content".equals(photo.getScheme())
                        ? new Uri[]{photo} : null);
            }
            return;
        }
        if (request != SAVE_DOCUMENT) {
            return;
        }
        String source = downloadUrl;
        downloadUrl = null;
        if (result == RESULT_OK && data != null && data.getData() != null && source != null) {
            Uri destination = data.getData();
            String cookies = CookieManager.getInstance().getCookie(source);
            new Thread(() -> saveDocument(source, cookies, destination), "MoccaCream-documento").start();
        }
    }

    private void saveDocument(String source, String cookies, Uri destination) {
        String expectedType = documentType(Uri.parse(source));
        HttpURLConnection connection = null;
        int message = R.string.document_save_error;
        try {
            if (expectedType == null) {
                throw new IOException("Tipo de descarga desconocido");
            }
            connection = (HttpURLConnection) new URL(source).openConnection(Proxy.NO_PROXY);
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(5000);
            connection.setReadTimeout("application/zip".equals(expectedType) ? 120000 : 5000);
            connection.setRequestProperty("Cookie", cookies);
            int response = connection.getResponseCode();
            String contentType = connection.getContentType();
            if (response == HttpURLConnection.HTTP_OK && contentType != null && contentType.startsWith(expectedType)) {
                try (InputStream input = connection.getInputStream();
                     OutputStream output = getContentResolver().openOutputStream(destination)) {
                    if (output == null) {
                        throw new IOException("No se pudo abrir el destino");
                    }
                    byte[] buffer = new byte[8192];
                    int length;
                    while ((length = input.read(buffer)) != -1) {
                        output.write(buffer, 0, length);
                    }
                }
                message = R.string.document_saved;
            }
        } catch (IOException error) {
            Log.w("MoccaCream", "No se pudo guardar el documento", error);
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
        int notification = message;
        runOnUiThread(() -> Toast.makeText(this, notification, Toast.LENGTH_SHORT).show());
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (photoSelection != null) {
            photoSelection.onReceiveValue(null);
            photoSelection = null;
        }
        if (webView != null) {
            setContentView(new FrameLayout(this));
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    public final class ReceiptPrinter {
        @JavascriptInterface
        public void printReceipt() {
            runOnUiThread(() -> {
                if (webView != null && webView.getUrl() != null && isReceipt(Uri.parse(webView.getUrl()))) {
                    PrintManager printer = getSystemService(PrintManager.class);
                    String title = getString(R.string.receipt);
                    printer.print(title, webView.createPrintDocumentAdapter(title), new PrintAttributes.Builder().build());
                }
            });
        }
    }
}
