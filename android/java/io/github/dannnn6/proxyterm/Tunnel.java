package io.github.dannnn6.proxyterm;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.VpnService;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import java.io.IOException;
import java.util.concurrent.atomic.AtomicBoolean;

/** One foreground service owns one native process and, optionally, the Android VPN. */
public final class Tunnel extends VpnService {
    static final String STOP = "io.github.dannnn6.proxyterm.STOP";
    static final String TEST = "io.github.dannnn6.proxyterm.TEST";
    static final String IP = "io.github.dannnn6.proxyterm.IP";
    static final String PREFS = "settings";
    private static final String CHANNEL = "connection";
    private static final int NOTICE = 17;

    static volatile boolean running;
    static volatile boolean ready;
    static volatile boolean disconnecting;
    static volatile boolean visible;
    static volatile boolean checkingIp;
    static volatile String ip = "";
    static volatile String traffic = "";
    static volatile String status = "Отключено";
    static volatile String result = "Проверка ещё не запускалась";
    private final AtomicBoolean check = new AtomicBoolean(true);
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile Core core;
    private Thread worker;
    private Thread sampler;
    private Thread ipWorker;
    private boolean destroyed;

    private Notification notification(String title) {
        Intent open = new Intent(this, MainActivity.class);
        Intent stop = new Intent(this, Tunnel.class).setAction(STOP);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_upload_done)
                .setContentTitle("ProxyTerm")
                .setContentText(title)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE))
                .addAction(new Notification.Action.Builder(null, "Отключить",
                        PendingIntent.getService(this, 1, stop, PendingIntent.FLAG_IMMUTABLE)).build())
                .build();
    }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        String action = intent == null ? null : intent.getAction();
        if (STOP.equals(action)) {
            if (core == null) stopSelf();
            else disconnect();
            return START_NOT_STICKY;
        }
        if (IP.equals(action)) {
            if (!running) stopSelf();
            else if (ready && !checkingIp) {
                checkingIp = true;
                ip = "Проверяем IP выхода…";
                Core owner = core;
                ipWorker = new Thread(() -> checkIp(owner), "ProxyTerm-IP");
                ipWorker.start();
            }
            return START_NOT_STICKY;
        }
        if (TEST.equals(action)) {
            if (running) check.set(true);
            else stopSelf();
            return START_NOT_STICKY;
        }
        if (running) return START_NOT_STICKY;
        Journal.clear();
        check.set(true);
        running = true;
        ready = false;
        status = "Запускаем ядро…";
        result = "Ожидаем запуск";
        NotificationManager notices = getSystemService(NotificationManager.class);
        notices.createNotificationChannel(new NotificationChannel(CHANNEL, "Подключение",
                NotificationManager.IMPORTANCE_LOW));
        startForeground(NOTICE, notification(status));
        core = new Core(this);
        Core owner = core;
        worker = new Thread(() -> runCore(owner), "ProxyTerm-core");
        worker.start();
        return START_NOT_STICKY;
    }

    private ParcelFileDescriptor establishTunnel() throws Exception {
        if (prepare(this) != null) throw new IOException("VPN not authorized");
        // Exclude only the client UID so the core's outbound sockets cannot loop into the VPN.
        ParcelFileDescriptor descriptor = new Builder().setSession("ProxyTerm")
                .setMtu(1500).addAddress("198.18.0.1", 30).addDnsServer("198.18.0.2")
                .addRoute("0.0.0.0", 0).addDisallowedApplication(getPackageName()).establish();
        if (descriptor == null) throw new IOException("VPN not established");
        return descriptor;
    }

    // A previous IP check or sampler can return after a quick reconnect.
    private void publish(Core owner, Runnable update) {
        main.post(() -> {
            if (core == owner && !disconnecting) update.run();
        });
    }

    private void checkIp(Core owner) {
        try {
            String address = owner.exitIp();
            publish(owner, () -> {
                ip = "IP выхода узла · " + address;
                Journal.add("Проверка IP через узел выполнена");
                checkingIp = false;
            });
        } catch (Exception error) {
            publish(owner, () -> {
                ip = "Не удалось получить IP выхода";
                Journal.add("Нет ответа ipify через выбранный маршрут");
                checkingIp = false;
            });
        }
    }

    private void sampleTraffic(Core owner) {
        while (!disconnecting && core == owner && owner.alive()) {
            if (visible) {
                try {
                    String value = owner.sample();
                    publish(owner, () -> traffic = value);
                } catch (Exception error) {
                    publish(owner, () -> traffic = "Статистика временно недоступна");
                }
            }
            try {
                Thread.sleep(1000);
            } catch (InterruptedException stopped) {
                return;
            }
        }
    }

    private void runCore(Core owner) {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        boolean vpn = prefs.getBoolean("vpn", true);
        int port = prefs.getInt("port", 18082);
        Journal.add(vpn ? "Запуск VPN устройства" : "Запуск локального прокси");
        String phase = "чтение профиля";
        String failure = null;
        try {
            java.util.List<String> nodes = Profiles.read(this);
            if (disconnecting) return;
            phase = "создание интерфейса VPN";
            try (ParcelFileDescriptor tun = vpn ? establishTunnel() : null) {
                if (disconnecting) return;
                if (vpn) Journal.add("Android создал интерфейс VPN");
                phase = null;
                owner.launch(nodes, prefs.getInt("choice", 0), port, tun);
            }
            if (disconnecting) return;
            publish(owner, () -> {
                status = vpn ? "VPN · TUN активен" : "Прокси · 127.0.0.1:" + port;
                getSystemService(NotificationManager.class).notify(NOTICE, notification(status));
                Journal.add("API отвечает · " + status);
                ready = true;
                sampler = new Thread(() -> sampleTraffic(owner), "ProxyTerm-traffic");
                sampler.start();
            });
            while (!disconnecting && owner.alive()) {
                if (check.getAndSet(false)) {
                    publish(owner, () -> result = "Проверяем маршрут…");
                    String report;
                    try {
                        report = owner.test();
                    } catch (Exception error) {
                        report = "Ошибка проверки через API · " + error.getClass().getSimpleName();
                    }
                    String message = report;
                    publish(owner, () -> {
                        result = message;
                        Journal.add(result);
                    });
                }
                Thread.sleep(400);
            }
            if (!disconnecting) failure = "Mihomo завершился · код " + owner.exitCode();
        } catch (Core.PortUnavailable error) {
            failure = "порт " + port + " занят или недоступен";
        } catch (Exception error) {
            if (!disconnecting) {
                failure = phase == null ? owner.failure(error) : phase + " · " + error.getClass().getSimpleName();
            }
        } finally {
            Thread.interrupted(); // Allow close() to wait for the child even after cancellation.
            owner.close();
            String reason = failure;
            main.post(() -> finish(owner, reason));
        }
    }

    // Android stays bound to VpnService while the child holds the TUN descriptor.
    // Release it before stopSelf(), without waiting for onDestroy or a network timeout.
    private void disconnect() {
        if (core == null || disconnecting) return;
        disconnecting = true;
        ready = false;
        status = "Отключение…";
        result = "Останавливаем ядро";
        Journal.add(status);
        worker.interrupt();
        new Thread(core::close, "ProxyTerm-stop").start();
    }

    private void finish(Core owner, String failure) {
        if (core != owner) return;
        if (sampler != null) sampler.interrupt();
        if (ipWorker != null) ipWorker.interrupt();
        core = null;
        worker = sampler = ipWorker = null;
        traffic = "";
        ip = "";
        checkingIp = false;
        ready = false;
        status = disconnecting || failure == null ? "Отключено" : "Ошибка · " + failure;
        Journal.add(status);
        result = "Проверка ещё не запускалась";
        disconnecting = false;
        running = false;
        if (!destroyed) {
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
        }
    }

    @Override public void onRevoke() {
        // VpnService can dispatch revocation on a Binder thread.
        Core owner = core;
        main.post(() -> {
            if (core == owner) disconnect();
        });
    }

    @Override public void onDestroy() {
        destroyed = true;
        disconnect();
        super.onDestroy();
    }
}
