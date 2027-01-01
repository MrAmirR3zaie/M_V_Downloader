# MediaVault (فارسی)

کتابخانه و ابزار خط فرمان برای دانلود موزیک، ویدیو، صدا، زیرنویس، پلی‌لیست و کلیپ از
یوتیوب و همه سایت‌های پشتیبانی‌شده توسط yt-dlp.

نویسنده: **MrAmirRezaie** · گیت‌هاب: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)

## نصب

```bash
pip install mediavault
```

قابلیت‌های اضافه (اختیاری):

```bash
pip install "mediavault[crypto]"   # رمزگذاری فایل
pip install "mediavault[tray]"     # آیکون سینی سیستم
pip install "mediavault[cloud]"    # پشتیبان‌گیری S3
pip install "mediavault[gui]"      # کشیدن و رها کردن در پنجره
pip install "mediavault[all]"      # همه
```

ffmpeg برای استخراج صدا، ادغام، GIF و ویرایش ویدیو لازم است. برای تبدیل گفتار به نوشته:
`pip install "mediavault[whisper]"`.

## نمونه دستورها

```bash
mediavault video "URL" -r 1080 --quality-profile iphone
mediavault playlist "URL" -f mp3 --items 1:10 --match-title python
mediavault queue add "URL1" "URL2" -t music --priority 5 --at "2026-12-31 22:00:00"
mediavault queue run -n 3 --retry-failed
mediavault gui
mediavault rss add "https://example.com/feed.xml" --dir podcasts
mediavault sync add "https://www.youtube.com/playlist?list=XXXX" -t music
mediavault storage report ./downloads
mediavault storage cleanup ./downloads --yes
mediavault presets list
mediavault convert ./downloads/*.mp4 --preset mp3_320 -o ./audio
mediavault subs convert film.srt --to ass
mediavault autostart enable
mediavault serve --host 127.0.0.1 --port 8765 --api-key SECRET
```

## پیام‌های فارسی

```bash
mediavault --lang fa video "URL" --dry-run
```

## قابلیت‌های نسخه 3.0.1

- اجرای موازی صف با `mediavault queue run -j 4`
- محدودیت سرعت برای هر کار: `mediavault queue add URL --rate-limit 2M`
- پنجره زمانی صف: `mediavault queue run --window "23:00-06:00"` یا تنظیم `queue_window`
- تلاش خودکار مجدد در یک اجرا: `mediavault queue run --max-attempts 3` یا `queue_max_attempts`
- خاموش کردن سیستم پس از پایان صف: `mediavault queue run --shutdown`
- API صف: `POST /api/queue/run` با `concurrency` و `max_attempts`؛ `POST /api/queue/add` با `speed_limit`
- رفع خطای منطقه زمانی در ویندوز (بسته `tzdata` و پشتیبانی UTC)

## قابلیت‌های نسخه 3.0.0

- پایگاه داده SQLite و کتابخانه رسانه با اسکن، جستجو، کاور، تغییر نام و حذف
- داشبورد وب با پیشرفت زنده WebSocket و API گسترده
- ورود چندکاربره با نقش‌ها، توکن هش‌شده، اتصال دستگاه، لاگ ممیزی و محافظت SSRF
- زمان‌بندی پنجره‌ای، صف موازی، دانلود مستقیم HTTP با ادامه و تورنت اختیاری
- ابزارهای رسانه: تشخیص صحنه، فشرده‌سازی هوشمند، حذف لوگو، کاور و صف تبدیل
- استخراج‌کننده‌های بیشتر، پلاگین، ورکر توزیع‌شده، OAuth، آمار و پشتیبان تأییدشده
- تم روشن/تاریک، تب کتابخانه، پخش‌کننده ffplay و پیشرفت در سینی سیستم
- راهنمای کامل: `docs/phase2.md`

## قابلیت‌های نسخه 2.4.0

- پنجره دسکتاپ با پیشرفت زنده (حجم، سرعت، زمان باقی‌مانده، درصد)، صف، تاریخچه و تنظیمات
- توقف، ادامه و لغو دانلود
- کشیدن و رها کردن لینک (اختیاری) و سینی سیستم (اختیاری)
- پروفایل‌های هوشمند کیفیت: بهترین، سازگار، کوچک‌ترین، آیفون، اندروید، تبلت، دسکتاپ و فقط صدا
- اشتراک RSS و پادکست با بررسی زمان‌بندی‌شده
- همگام‌سازی پلی‌لیست و کانال: فقط موارد جدید دانلود می‌شوند
- رویدادها، وبهوک با امضای HMAC، سیاست تلاش مجدد با فاصله افزایشی
- API غیرهم‌زمان در پایتون (`AsyncMVDownloader`)
- رمزگذاری فایل و پوشه با AES-GCM (بسته `cryptography`)
- پشتیبان‌گیری ابری: WebDAV، Dropbox، Google Drive و S3 (بسته `boto3`)
- مدیریت فضای ذخیره‌سازی: حجم دیسک، فایل‌های تکراری، بزرگ و موقت
- خروجی و ورودی تنظیمات با پنهان کردن رمزها
- REST API با کلید دسترسی، محدودیت نرخ، OpenAPI، صفحه‌بندی و کارهای غیرهم‌زمان
- پیش‌تنظیم‌های تبدیل، تبدیل قالب زیرنویس و ویرایش‌های بیشتر ffmpeg
- اجرای خودکار در شروع سیستم (لینوکس، مک، ویندوز)
- به‌روزرسانی خود برنامه با بازگردانی در صورت خطا (`mediavault update --app`)
- فایل Docker و مستندات بیشتر

## مستندات کامل

- [نصب](../installation.md)
- [شروع سریع](../quickstart.md)
- [خط فرمان](../cli.md)
- [پنجره دسکتاپ](../gui.md)
- [کتابخانه و API غیرهم‌زمان](../library.md)
- [REST API](../rest-api.md)
- [تنظیمات](../configuration.md)
- [امنیت](../security.md)
- [رفع اشکال](../troubleshooting.md)
- [پرسش‌های رایج](../faq.md)
- [Docker](../docker.md)
- [تغییرات نسخه‌ها](../release-notes.md)

## حقوقی و حریم خصوصی

- [سیاست حفظ حریم خصوصی](../privacy.md)
- [راهنمای استفاده قانونی](../legal.md)

فقط محتوایی را دانلود کنید که اجازه آن را دارید.
