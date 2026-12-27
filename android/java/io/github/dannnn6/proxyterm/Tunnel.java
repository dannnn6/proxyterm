package io.github.dannnn6.proxyterm;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.VpnService;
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
    static volatile boolean visible;
    static volatile boolean checkingIp;
    static volatile String ip = "";
    static volatile String traffic = "";
    static volatile String status = "Отключено";
    static volatile String result = "Проверка ещё не запускалась";
    private final AtomicBoolean check = new AtomicBoolean(true);
    private volatile boolean stopping;
    private Thread worker;
    private Core core;
    private Thread sampler;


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
            stopSelf();
            return START_NOT_STICKY;
        }
        if (IP.equals(action)) {
            if (!running) stopSelf();
            else if (ready && !checkingIp) {
                checkingIp = true;
                ip = "Проверяем IP выхода…";
                new Thread(this::checkIp, "ProxyTerm-IP").start();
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
        running = true;
        ready = false;
        status = "Запускаем ядро…";
        result = "Ожидаем запуск";
        NotificationManager notices = getSystemService(NotificationManager.class);
        notices.createNotificationChannel(new NotificationChannel(CHANNEL, "Подключение",
                NotificationManager.IMPORTANCE_LOW));
        startForeground(NOTICE, notification(status));
        core = new Core(this);
        worker = new Thread(this::runCore, "ProxyTerm-core");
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

    private void checkIp() {
        try {
            String address = core.exitIp();
            if (!stopping) {
                ip = "IP выхода узла · " + address;
                Journal.add("Проверка IP через узел выполнена");
            }
        } catch (Exception error) {
            if (!stopping) {
                ip = "Не удалось получить IP выхода";
                Journal.add("Нет ответа ipify через выбранный маршрут");
            }
        } finally {
            if (!stopping) checkingIp = false;
        }
    }

    private void sampleTraffic() {
        while (!stopping && core.alive()) {
            if (visible) {
                try {
                    String value = core.sample();
                    if (!stopping) traffic = value;
                } catch (Exception error) {
                    if (!stopping) traffic = "Статистика временно недоступна";
                }
            }
            try {
                Thread.sleep(1000);
            } catch (InterruptedException stopped) {
                return;
            }
        }
    }

    private void runCore() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        boolean vpn = prefs.getBoolean("vpn", true);
        int port = prefs.getInt("port", 18082);
        Journal.add(vpn ? "Запуск VPN устройства" : "Запуск локального прокси");
        String phase = "чтение профиля";
        try {
            java.util.List<String> nodes = Profiles.read(this);
            phase = "создание интерфейса VPN";
            try (ParcelFileDescriptor tun = vpn ? establishTunnel() : null) {
                if (stopping) return;
                if (vpn) Journal.add("Android создал интерфейс VPN");
                phase = null;
                core.launch(nodes, prefs.getInt("choice", 0), port, tun);
            }
            if (stopping) return;
            phase = "обновление уведомления";
            status = vpn ? "VPN · TUN активен" : "Прокси · 127.0.0.1:" + port;
            getSystemService(NotificationManager.class).notify(NOTICE, notification(status));
            Journal.add("API отвечает · " + status);
            ready = true;
            sampler = new Thread(this::sampleTraffic, "ProxyTerm-traffic");
            sampler.start();
            while (!stopping && core.alive()) {
                if (check.getAndSet(false)) {
                    result = "Проверяем маршрут…";
                    try {
                        int delay = core.test();
                        if (!stopping) result = (vpn ? "Проверка узла · " : "Прокси · HTTP 204 · ") + delay + " мс";
                    } catch (Exception error) {
                        if (!stopping) result = "Нет ответа от тестового сайта через узел";
                    }
                    if (!stopping) Journal.add(result);
                }
                Thread.sleep(400);
            }
            if (!stopping) fail("Mihomo завершился · код " + core.exitCode());
        } catch (Core.PortUnavailable error) {
            if (!stopping) fail("порт " + port + " занят или недоступен");
        } catch (Exception error) {
            if (!stopping) {
                String reason = phase == null ? core.failure(error)
                        : phase + " · " + error.getClass().getSimpleName();
                if (!stopping) fail(reason);
            }
        } finally {
            core.close();
            if (!stopping) stopSelf();
        }
    }

    private void fail(String reason) {
        ready = false;
        status = "Ошибка · " + reason;
        Journal.add(status);
    }

    @Override public void onRevoke() {
        stopSelf();
    }

    @Override public void onDestroy() {
        stopping = true;
        if (worker != null) worker.interrupt();
        if (sampler != null) sampler.interrupt();
        if (core != null) core.close();
        traffic = "";
        ip = "";
        checkingIp = false;
        running = false;
        ready = false;
        if (!status.startsWith("Ошибка")) {
            status = "Отключено";
            Journal.add(status);
        }
        result = "Проверка ещё не запускалась";
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
