## ProxyTerm 0.7.6 · Linux, Windows и Android Preview

В Android Preview исправлена остановка VPN из окна и уведомления. Для получения IPv4 прокси сначала используется системный DNS Android, затем при необходимости DNS over HTTPS Cloudflare и Google. В журнале появились результаты определения адреса узла.

Сохраните источник профиля перед удалением старой preview. После установки импортируйте профиль заново. Если подключение прервётся, откройте «Диагностика» и скопируйте журнал. Работа на конкретном телефоне требует проверки.

Для Linux и Windows функциональность не менялась.

```bash
curl -fsSL https://raw.githubusercontent.com/dannnn6/proxyterm/v0.7.6/get.sh | bash -s -- server
```

- **Linux SSH** — распакуйте `ProxyTerm-0.7.6-linux-x86_64.tar.gz` и запустите `sudo bash install.sh` из каталога архива. Для повторного входа используйте `sudo proxyterm tui`.
- **Linux GUI** — установите `sudo apt install ./proxyterm-desktop_0.7.6_amd64.deb`.
- **Windows x64** — распакуйте весь архив `ProxyTerm-0.7.6-windows-x64.zip`, запустите `ProxyTerm.exe`. Подписи Authenticode нет.
- **Android 9+ ARM64** — экспериментальный APK. Подпись preview может измениться между выпусками. При смене ключа потребуется удалить прежнюю preview-версию вместе с её данными. VPN рассчитан на IPv4.
- **SHA256SUMS** — суммы файлов выпуска. Архив `mihomo-1.19.34-source.tar.gz` содержит изменённое ядро Android в исходном виде.

Настольные приложения используют отдельный профиль. Только Linux-служба автоматически обновляет подписку. Проверить конкретный сайт можно из TUI через «Диагностика → Проверка маршрута». Перед включением TUN на сервере подготовьте доступ к независимой консоли.

[Инструкции](https://github.com/dannnn6/proxyterm/blob/v0.7.6/README.md) · [Модель безопасности](https://github.com/dannnn6/proxyterm/blob/v0.7.6/SECURITY.md)
