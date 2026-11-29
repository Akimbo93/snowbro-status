# snowbro-status

Статус подъёмников курорта Amirsoy для сайта [snowbro.uz](https://snowbro.uz): режим работы на сегодня
(из канала курорта в Telegram) и ходят ли ещё кабины гондолы после закрытия (по камере на верхней станции).

GitHub Actions запускает проверку по расписанию (`.github/workflows/status.yml`) и кладёт результат
`status.json` на сайт. Сайт перечитывает его раз в 5 минут, пересобирать сайт не нужно.

- `scripts/fetch-status.py` – часы работы из t.me/amirsoy_resort (текст постов и OCR ежедневной карточки)
- `scripts/gondola-status.py` – движение кабин по кадрам камеры
- `scripts/cams-status.py` + `.github/workflows/cams.yml` – раз в 10 минут: какие камеры в эфире → `data/cams.json` на сайте
- `public/data/status.json` – запасной вариант, если с сайта не прочитался прежний статус
