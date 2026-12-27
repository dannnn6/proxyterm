package io.github.dannnn6.proxyterm;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.VpnService;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputFilter;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.List;

public final class MainActivity extends Activity {
    private static final int MINT = 0xff61dec3, PANEL = 0xff192634, INK = 0xff0e161f;
    private static final int LIGHT = 0xffedf5f9, MUTED = 0xffadbed1, WARN = 0xffffb493;
    private static final int VPN = 18, NOTIFICATIONS = 19;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private List<String> nodes = new ArrayList<>();
    // Publish completion on the main thread. A replacement Activity observes it
    // even if the device rotated while the HTTPS request was in flight.
    private static boolean importing;
    private static int revision;
    private enum ImportFailure { CRYPT5, OTHER }
    private static ImportFailure importFailure;
    private int seenRevision;
    private TextView status, test, profile, note, traffic, ip, journal;
    private Button lookup;
    private Button toggle, select, mode, check, load, delete, port;

    private final Runnable refresh = new Runnable() {
        @Override public void run() {
            render();
            handler.postDelayed(this, 450);
        }
    };

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable shape(int color, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(radius));
        return bg;
    }

    private LinearLayout group(LinearLayout parent) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(18), dp(14), dp(18), dp(18));
        layout.setBackground(shape(PANEL, 20));
        add(parent, layout, 16);
        return layout;
    }

    private void add(LinearLayout parent, View child, int margin) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(margin);
        parent.addView(child, lp);
    }

    private TextView label(LinearLayout parent, String text, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextColor(color);
        view.setTextSize(size);
        if (bold) view.setTypeface(Typeface.DEFAULT_BOLD);
        view.setLineSpacing(dp(2), 1f);
        add(parent, view, 6);
        return view;
    }

    private Button button(LinearLayout parent, String text, Runnable click) {
        Button view = new Button(this);
        view.setAllCaps(false);
        view.setTextSize(15);
        view.setTextColor(LIGHT);
        view.setText(text);
        view.setGravity(Gravity.CENTER);
        view.setBackground(shape(0xff293c4e, 14));
        view.setMinHeight(dp(50));
        view.setPadding(dp(14), dp(10), dp(14), dp(10));
        view.setOnClickListener(v -> click.run());
        add(parent, view, 10);
        return view;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        prefs = getSharedPreferences(Tunnel.PREFS, MODE_PRIVATE);
        seenRevision = revision;
        try {
            nodes = Profiles.read(this);
        } catch (Exception ignored) {
            // A missing private cache is the initial empty state.
        }
        ScrollView scroll = new ScrollView(this);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(20), dp(15), dp(20), dp(24));
        scroll.addView(body);
        TextView title = label(body, "ProxyTerm", 28, LIGHT, true);
        title.setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.mark, 0, 0, 0);
        title.setCompoundDrawablePadding(dp(12));
        title.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout connection = group(body);
        status = label(connection, "", 23, MINT, true);
        test = label(connection, "", 14, MUTED, false);
        traffic = label(connection, "", 14, LIGHT, false);
        ip = label(connection, "", 15, LIGHT, false);
        toggle = button(connection, "Подключить", this::toggle);
        check = button(connection, "Проверить маршрут", () ->
                startService(new Intent(this, Tunnel.class).setAction(Tunnel.TEST)));
        lookup = button(connection, "Проверить IP через узел · ipify", () ->
                startService(new Intent(this, Tunnel.class).setAction(Tunnel.IP)));
        LinearLayout servers = group(body);
        label(servers, "Серверы", 19, LIGHT, true);
        profile = label(servers, "", 14, MUTED, false);
        select = button(servers, "", this::choose);
        load = button(servers, "Добавить подписку", this::importProfile);
        delete = button(servers, "Удалить профиль", () -> new AlertDialog.Builder(this)
                .setTitle("Удалить сохранённые узлы?")
                .setPositiveButton("Удалить", (dialog, which) -> {
                    Profiles.clear(this);
                    nodes.clear();
                    prefs.edit().remove("choice").apply();
                    render();
                }).setNegativeButton("Отмена", null).show());
        delete.setTextColor(WARN);
        LinearLayout settings = group(body);
        label(settings, "Режим подключения", 19, LIGHT, true);
        mode = button(settings, "", () -> new AlertDialog.Builder(this)
                .setTitle("Режим подключения")
                .setItems(new String[]{"VPN устройства · IPv4", "Локальный HTTP / SOCKS5"},
                        (d, index) -> {
                            prefs.edit().putBoolean("vpn", index == 0).apply();
                            render();
                        }).show());
        port = button(settings, "", this::editPort);
        note = label(settings, "", 14, MUTED, false);
        LinearLayout diagnostics = group(body);
        label(diagnostics, "Диагностика", 19, LIGHT, true);
        label(diagnostics, "Журнал последнего подключения · без ссылок и адресов узлов", 14, MUTED, false);
        button(diagnostics, "Скопировать журнал", () -> {
            getSystemService(android.content.ClipboardManager.class).setPrimaryClip(
                    android.content.ClipData.newPlainText("ProxyTerm", Journal.snapshot()));
            toast("Журнал скопирован");
        });
        journal = label(diagnostics, "", 13, LIGHT, false);
        journal.setTypeface(Typeface.MONOSPACE);
        journal.setTextIsSelectable(true);
        label(body, "ProxyTerm 0.7.7    ·    Mihomo 1.19.34", 12, MUTED, false);
        setContentView(scroll);
        render();
    }

    private void render() {
        if (seenRevision != revision) {
            seenRevision = revision;
            try {
                nodes = Profiles.read(this);
            } catch (Exception e) {
                nodes.clear();
            }
        }
        if (importFailure != null && !isFinishing()) {
            ImportFailure failure = importFailure;
            importFailure = null;
            if (failure == ImportFailure.CRYPT5) {
                new AlertDialog.Builder(this).setTitle("Ссылки Crypt5 не поддерживаются")
                        .setMessage("Это формат Happ. Попросите у провайдера HTTPS-ссылку на список серверов "
                                + "или вставьте список URI. Base64 поддерживается для обычных списков URI. "
                                + "Сохранённый профиль не изменён.")
                        .setPositiveButton("Понятно", null).show();
            } else {
                toast("Импорт не удался. Проверьте сеть и формат HTTPS, URI или Base64.");
            }
        }
        boolean busy = Tunnel.running || importing;
        boolean vpn = prefs.getBoolean("vpn", true);
        int choice = prefs.getInt("choice", 0);
        int number = prefs.getInt("port", 18082);
        status.setText(Tunnel.status);
        boolean failed = Tunnel.status.startsWith("Ошибка");
        status.setTextColor(failed ? WARN : Tunnel.ready ? MINT : LIGHT);
        String events = Journal.snapshot();
        if (!events.contentEquals(journal.getText())) journal.setText(events);
        traffic.setVisibility(Tunnel.ready ? View.VISIBLE : View.GONE);
        traffic.setText(Tunnel.traffic);
        ip.setVisibility(Tunnel.ready && !Tunnel.ip.isEmpty() ? View.VISIBLE : View.GONE);
        ip.setText(Tunnel.ip);
        lookup.setVisibility(Tunnel.ready ? View.VISIBLE : View.GONE);
        lookup.setEnabled(!Tunnel.checkingIp);
        test.setText(failed ? "Подробности ниже в разделе «Диагностика»." : Tunnel.running ? Tunnel.result : nodes.isEmpty()
                ? "Добавьте подписку для первого подключения." : "Выберите сервер и подключитесь.");
        toggle.setText(Tunnel.disconnecting ? "Отключение…" : Tunnel.running ? "Отключить" : "Подключить");
        toggle.setBackground(shape(Tunnel.running ? WARN : MINT, 14));
        toggle.setTextColor(INK);
        toggle.setEnabled(!Tunnel.disconnecting && (Tunnel.running || (!nodes.isEmpty() && !importing)));
        toggle.setAlpha(toggle.isEnabled() ? 1f : .45f);
        check.setVisibility(Tunnel.ready ? View.VISIBLE : View.GONE);
        load.setText(importing ? "Загрузка…" : nodes.isEmpty() ? "Добавить подписку" : "Заменить профиль");
        profile.setText(nodes.isEmpty() ? "Нет сохранённых узлов" : "В профиле " + nodes.size() + " узл. · данные на устройстве");
        select.setText(choice > 0 && choice <= nodes.size()
                ? Profiles.label(nodes.get(choice - 1), choice) : "Автоматический выбор");
        select.setVisibility(nodes.isEmpty() ? View.GONE : View.VISIBLE);
        delete.setVisibility(nodes.isEmpty() ? View.GONE : View.VISIBLE);
        mode.setText(vpn ? "VPN устройства · IPv4" : "Локальный HTTP / SOCKS5");
        port.setVisibility(vpn ? View.GONE : View.VISIBLE);
        port.setText("Порт " + number + " · изменить");
        note.setText(vpn ? "Трафик приложений проходит через Android VPN. IPv6 отключён. Сам ProxyTerm исключён из туннеля."
                : "Укажите 127.0.0.1:" + number + " в нужном приложении. На этом устройстве порт доступен без пароля.");
        for (Button view : new Button[]{mode, load, delete, select, port}) {
            view.setEnabled(!busy);
            view.setAlpha(busy ? .48f : 1f);
        }
    }

    private void choose() {
        String[] choices = new String[nodes.size() + 1];
        choices[0] = "Автоматический выбор";
        for (int i = 0; i < nodes.size(); i++) choices[i + 1] = Profiles.label(nodes.get(i), i + 1);
        new AlertDialog.Builder(this).setTitle("Сервер")
                .setSingleChoiceItems(choices, prefs.getInt("choice", 0), (dialog, index) -> {
                    prefs.edit().putInt("choice", index).apply();
                    dialog.dismiss();
                    render();
                }).show();
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show();
    }

    private void importProfile() {
        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD |
                InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setSaveEnabled(false);
        input.setMaxLines(5);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(2097152)});
        AlertDialog prompt = new AlertDialog.Builder(this).setTitle("Импорт подписки")
                .setMessage("Вставьте HTTPS-ссылку или список URI в обычном виде либо в Base64. Crypt5 не поддерживается. Ссылка загружается напрямую и не сохраняется. Успешный импорт заменит профиль.")
                .setView(input).setNegativeButton("Отмена", null)
                .setPositiveButton("Импортировать", (dialog, which) -> {
                    String value = input.getText().toString();
                    input.setText("");
                    importing = true;
                    render();
                    android.content.Context app = getApplicationContext();
                    new Thread(() -> importInBackground(app, value), "ProxyTerm-import").start();
                }).create();
        prompt.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        prompt.show();
    }

    private static void importInBackground(android.content.Context app, String value) {
        Handler main = new Handler(Looper.getMainLooper());
        try {
            Profiles.save(app, value);
            main.post(() -> {
                app.getSharedPreferences(Tunnel.PREFS, MODE_PRIVATE).edit().putInt("choice", 0).apply();
                revision++;
                importing = false;
            });
        } catch (Exception error) {
            ImportFailure failure = error instanceof SubscriptionParser.UnsupportedCrypt5
                    ? ImportFailure.CRYPT5 : ImportFailure.OTHER;
            main.post(() -> {
                importFailure = failure;
                importing = false;
            });
        }
    }

    private void editPort() {
        EditText value = new EditText(this);
        value.setInputType(InputType.TYPE_CLASS_NUMBER);
        value.setText(String.valueOf(prefs.getInt("port", 18082)));
        value.selectAll();
        new AlertDialog.Builder(this).setTitle("Порт HTTP / SOCKS5").setView(value)
                .setNegativeButton("Отмена", null).setPositiveButton("Сохранить", (d, w) -> {
                    try {
                        int n = Integer.parseInt(value.getText().toString());
                        if (n < 1024 || n > 65535) throw new NumberFormatException();
                        prefs.edit().putInt("port", n).apply();
                        render();
                    } catch (NumberFormatException error) {
                        toast("Укажите порт от 1024 до 65535.");
                    }
                }).show();
    }

    private void toggle() {
        if (Tunnel.running) {
            toggle.setEnabled(false);
            startService(new Intent(this, Tunnel.class).setAction(Tunnel.STOP));
            return;
        }
        if (Build.VERSION.SDK_INT >= 33 && !prefs.getBoolean("asked", false) &&
                checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            prefs.edit().putBoolean("asked", true).apply();
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATIONS);
            return;
        }
        connect();
    }

    private void connect() {
        if (prefs.getBoolean("vpn", true)) {
            Intent intent = VpnService.prepare(this);
            if (intent != null) {
                startActivityForResult(intent, VPN);
                return;
            }
        }
        startForegroundService(new Intent(this, Tunnel.class));
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code == NOTIFICATIONS && results.length > 0) connect();
    }

    @Override protected void onActivityResult(int request, int resultCode, Intent data) {
        super.onActivityResult(request, resultCode, data);
        if (request == VPN && resultCode == RESULT_OK) connect();
    }

    @Override protected void onResume() {
        super.onResume();
        Tunnel.visible = true;
        handler.post(refresh);
    }

    @Override protected void onPause() {
        Tunnel.visible = false;
        handler.removeCallbacks(refresh);
        super.onPause();
    }
}
