## ProxyTerm 0.7.1 · Linux, Windows и Android Preview

В этом выпуске установщик и приложения объясняют ошибку при вставке Crypt5. Поддерживаются обычная HTTPS-подписка и список серверов в формате URI или Base64. При ошибке существующий профиль сохраняется.

```bash
curl -fsSL https://raw.githubusercontent.com/dannnn6/proxyterm/v0.7.1/get.sh | bash -s -- server
```

- **Linux SSH** — распакуйте `ProxyTerm-0.7.1-linux-x86_64.tar.gz` и запустите `sudo bash install.sh` из каталога архива. Для повторного входа используйте `sudo proxyterm tui`.
- **Linux GUI** — установите `sudo apt install ./proxyterm-desktop_0.7.1_amd64.deb`.
- **Windows x64** — распакуйте весь архив `ProxyTerm-0.7.1-windows-x64.zip`, запустите `ProxyTerm.exe`. Подписи Authenticode нет.
- **Android 9+ ARM64** — экспериментальный APK. Подпись preview может измениться между выпусками. При смене ключа потребуется удалить прежнюю preview-версию вместе с её данными. VPN рассчитан на IPv4.
- **SHA256SUMS** — суммы файлов выпуска. Архив `mihomo-1.19.34-source.tar.gz` содержит изменённое ядро Android в исходном виде.

Настольные приложения используют отдельный профиль. Только Linux-служба автоматически обновляет подписку. Проверить конкретный сайт можно из TUI через «Диагностика → Проверка маршрута». Перед включением TUN на сервере подготовьте доступ к независимой консоли.

[Инструкции](https://github.com/dannnn6/proxyterm/blob/v0.7.1/README.md) · [Модель безопасности](https://github.com/dannnn6/proxyterm/blob/v0.7.1/SECURITY.md)
