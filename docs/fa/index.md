# MV Downloader (فارسی)

کتابخانه و ابزار خط فرمان برای دانلود موزیک، ویدیو، صدا، زیرنویس، پلی‌لیست و کلیپ از
یوتیوب و همه سایت‌های پشتیبانی‌شده توسط yt-dlp.

نویسنده: **MrAmirRezaie** · گیت‌هاب: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)

## نصب

```bash
pip install mv-downloader
```

ffmpeg برای استخراج صدا، ادغام، GIF و ویرایش ویدیو لازم است. برای تبدیل گفتار به نوشته:
`pip install "mv-downloader[whisper]"`.

## نمونه دستورها

```bash
mv-downloader video "URL" -r 1080 --embed-subs --sub-langs en,fa
mv-downloader playlist "URL" -f mp3 --items 1:10 --match-title python
mv-downloader clip "URL" --start 1:30 --end 2:00 --mode audio
mv-downloader queue add "URL1" "URL2" -t music --priority 5 --at "2026-12-31 22:00:00"
mv-downloader queue run -n 3 --retry-failed
mv-downloader summarize "URL" --max-sentences 4
mv-downloader translate-subs "URL" --to fa --memory memory.json
mv-downloader chunks "https://site/file.mp4" --parts 4 --proxies "http://p1,http://p2"
mv-downloader edit burn-subs movie.mp4 --subs movie.fa.srt
mv-downloader edit compress movie.mp4 --crf 28 --gpu
mv-downloader vault save mylogin cookies.txt
mv-downloader serve --host 127.0.0.1 --port 8765
```

## پیام‌های فارسی

```bash
mv-downloader --lang fa video "URL" --dry-run
```

## قابلیت‌های نسخه 2.3.0

- صف با اولویت و زمان‌بندی (`--priority`, `--at`) و نمایش فایل‌های نیمه‌کاره (`queue partial`)
- دانلود تکه‌ای هم‌زمان از چند پروکسی (`chunks`)
- تبدیل خودکار فرمت با `--convert-to`
- کلیپ فقط صدا یا فقط تصویر با `clip --mode`
- زیرنویس سوزانده‌شده، حذف سکوت، متن روی ویدیو، تغییر اندازه و چرخش، فشرده‌سازی با GPU
- خلاصه ویدیو و ساخت فصل از روی زیرنویس (`summarize`)
- ترجمه زیرنویس با چند سرویس جایگزین و حافظه ترجمه
- تشخیص خودکار زبان زیرنویس و جستجو در فایل‌های زیرنویس (`search-subs`)
- پیشنهاد عنوان، توضیح و برچسب (`suggest`)
- جستجو در تاریخچه (`history --search`)
- صفحه وب کامل با پیشرفت زنده از طریق WebSocket، صف و تنظیمات
- تکمیل خودکار خط فرمان (`completion bash|zsh|fish`)
- انتخاب تعاملی فرمت (`pick`)
- خزانه رمزگذاری‌شده کوکی (`vault`)
- بررسی سلامت (`health`) و لینک گزارش خطا (`report-issue`)
- انتشار خودکار به PyPI، مستندات آنلاین و ساخت فایل اجرایی

## حقوقی و حریم خصوصی

- [سیاست حفظ حریم خصوصی](../privacy.md)
- [راهنمای استفاده قانونی](../legal.md)

فقط محتوایی را دانلود کنید که اجازه آن را دارید.
