# BONGO
### ممرّ الحلول المتكامل · Integrated Solutions Platform

<div align="center">

**منصة قابلة للتوسّع لاكتشاف الخدمات وربطها وتشغيلها ومراقبتها من مكان واحد.**

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/) [![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white)](https://github.com/zkwr1081-source/bongo-platform/actions)

</div>

---

## ✨ نظرة عامة

BONGO مشروع لبناء ممرّ موحّد للحلول والخدمات، مع بنية قابلة للتوسّع تسمح باكتشاف الخدمات والتكامل معها وتشغيلها ومتابعة صحتها.

## 🧩 المكوّنات الأساسية

| المكوّن | الدور |
|---|---|
| Service Discovery | اكتشاف الخدمات المسجّلة |
| Integration Layer | ربط الخدمات وتنسيق التكامل |
| API | واجهة الوصول البرمجية |
| Client Interface | واجهة العميل |
| Authentication Session | إدارة جلسات المصادقة |
| Runtime | تشغيل الخدمات |
| Health Monitoring | مراقبة الحالة |
| Plugin-ready Architecture | قابلية التوسّع بالإضافات |

> سجل التشغيل يحتوي على 10 عمليات منفذة صراحةً ومختبرة. لا توجد خدمات مولّدة بأسماء عامة أو نتائج نجاح شكلية. مواصفات الوكلاء المنطقية منفصلة عن التنفيذ الفعلي وتتطلب مزود نموذج مضبوطاً.

العمليات الحالية: `system.ping`, `system.info`, `utility.echo`, `text.normalize_arabic`, `text.word_count`, `data.json_validate`, `data.csv_profile`, `text.extract_emails`, `security.sha256_text`, `text.slugify`. كتالوج البيع يعرض خمس خدمات فقط، وكل عرض مرتبط بمعرّف عملية منفذة.

## 🚀 التشغيل المحلي

- **API:** http://127.0.0.1:8092
- **Client:** http://127.0.0.1:8093

ابدأ من ملفات الإعداد وتعليمات التشغيل الموجودة في المستودع، واضبط متغيرات البيئة المطلوبة قبل تشغيل الخدمات.

## 🧪 الجودة والتحقق

يحتوي المستودع على GitHub Actions للتحقق من بناء Python وتشغيل الاختبارات.

[عرض سير العمل والنتائج](https://github.com/zkwr1081-source/bongo-platform/actions)

## 🛡️ مبادئ المشروع

- الحفاظ على حدود واضحة بين الخدمات.
- جعل التكامل قابلاً للتوسّع والاختبار.
- عدم وضع كلمات المرور أو مفاتيح API داخل Git.
- التحقق من الصحة والاختبارات قبل النشر.

## تشغيل الوكلاء فعلياً

يتطلب التنفيذ اتصالاً بمزوّد متوافق مع واجهة OpenAI Chat Completions. اضبط القيم التالية في بيئة الخادم (ولا تحفظ المفتاح في Git):

```bash
export NEXORA_BASE_URL="https://api.openai.com/v1"
export NEXORA_API_KEY="YOUR_KEY"
export NEXORA_MODEL="YOUR_ENABLED_MODEL"
python server.py
```

افتح `http://127.0.0.1:8080` ثم انتقل إلى **الوكلاء** وأرسل مهمة. نقطة التنفيذ البرمجية هي `POST /api/agents/run`، وقائمة الوكلاء عبر `GET /api/agents`. افتراضياً تُرسل المهمة إلى وكيلي التنسيق والجودة، ويمكن تحديد حتى 10 معرّفات في الطلب. التنفيذ متزامن محدود بمهلة، وليس تشغيل وكلاء دائمين في الخلفية.

للتحقق من إعدادات المزوّد نفّذ:

```bash
python nexora_model_adapter.py
python -m unittest discover -s tests -p 'test_nexora*.py'
```

**الأمان:** الخادم يستمع افتراضياً على `127.0.0.1`. تسجيل الدخول يتطلب `BONGO_API_TOKEN` بطول 32 محرفاً على الأقل، والجلسة مؤقتة وتُرسل كـ Bearer Token. التنفيذ عبر `POST /service/{name}` فقط؛ طلبات GET تعرض بيانات الخدمة ولا تنفذها. اضبط `BONGO_ALLOWED_ORIGINS` للمصادر المسموح بها. لا تربط الخادم بواجهة عامة قبل HTTPS وحدود المعدل ومراجعة إعدادات الشبكة.

## 🛒 استقبال الطلبات والبيع عبر Telegram

يرتبط بوت Telegram مباشرة بسجل الخدمات الفعلية ومحرك التنفيذ، إضافة إلى إدارة الطلبات والمهام المحفوظة في SQLite:

- `/services` لعرض الخدمات المتاحة المرتبطة بمحرك التنفيذ.
- `/tools` لعرض الأدوات العامة القابلة للتشغيل.
- `/run SERVICE_ID JSON` لتنفيذ أداة، مثال: `/run text.word_count {"text":"مرحبا بالعالم"}`.
- `/platform` لعرض حالة المحرك والمهام المفتوحة.
- `/sales_agents` لعرض سجل مهام سير العمل؛ الإسناد لا يعني وجود وكلاء مستقلين يعملون تلقائياً.
- `/sales_task ORDER_ID STAGE STATUS` لتحديث حالة مهمة من الإدارة.
- `/myorders` لعرض طلبات المستخدم الحالي فقط.
- `/sales_orders` للإدارة لعرض الطلبات.
- `/sales_quote ORDER_ID AMOUNT CURRENCY NOTE` لإرسال عرض سعر.
- `/accept_quote ORDER_ID` لقبول العرض.
- `/sales_paid ORDER_ID` لتسجيل الدفع بعد التحقق الفعلي من وصوله خارج البوت.
- `/sales_start ORDER_ID` لنقل الطلب المدفوع إلى حالة قيد التنفيذ.
- أرسل ملفاً مع التعليق `/sales_deliver ORDER_ID` لتسليمه بعد بدء التنفيذ.

### إعداد البوت

اضبط المتغيرات في بيئة التشغيل ولا تحفظ رموز الوصول في Git. ولإنشاء رمز API عشوائي بطول كافٍ نفّذ محلياً:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

ثم احفظ الناتج في `BONGO_API_TOKEN` داخل مخزن الأسرار، ولا ترسله في المحادثات أو تحفظه في Git.

```dotenv
TELEGRAM_BOT_TOKEN=
ALLOWED_TELEGRAM_USER_IDS=
SALES_ADMIN_USER_IDS=
SALES_PAYMENT_INSTRUCTIONS=
SALES_DB_PATH=
SALES_ETH_ADDRESS=
SALES_USDT_ERC20_ADDRESS=
SALES_BTC_ADDRESS=
SALES_SHAM_CASH_ID=
BONGO_API_TOKEN=
BONGO_ALLOWED_ORIGINS=http://127.0.0.1:8093,http://localhost:8093
```

إذا تُرك `SALES_ADMIN_USER_IDS` فارغاً، تُستخدم قائمة `ALLOWED_TELEGRAM_USER_IDS` كقائمة إدارة. قاعدة البيانات الافتراضية هي `data/sales.sqlite3`، وتُنشأ تلقائياً. اختيارات الخدمة واللغة وسياق المحادثة ومهام الطلب محفوظة بعد إعادة التشغيل. عناوين الاستلام تُقرأ من متغيرات البيئة فقط ولا توجد قيم افتراضية مضمنة في المصدر.

**حدود الدفع:** لا يوجد مزود دفع إلكتروني مربوط في هذا الإصدار. يقبل البوت الطلبات ويصدر عروض الأسعار، لكن الإدارة تتحقق يدوياً من التحويل أو الدفع قبل استخدام `/sales_paid`. لا تُرسل بيانات البطاقات أو كلمات المرور إلى البوت، ولا يتم التسليم قبل حالة `paid`. الأسعار تُحدد بعد مراجعة نطاق الخدمة ولا توجد أسعار أو أرباح مفترضة في الكتالوج.

## 🤝 المساهمة

افتح Issue لوصف المشكلة أو الاقتراح، ثم قدّم Pull Request صغيراً يوضح التغيير وطريقة اختباره.

<div align="center">

**BONGO · Build. Connect. Orchestrate.**

</div>

## فرصة شراء أو ترخيص المشروع

المشروع متاح لمناقشة الاستحواذ أو الترخيص. يمكن للمشتري طلب مراجعة فنية للنطاق الحالي والملفات والاختبارات قبل تقديم عرض. لا يُدّعى وجود إيرادات أو جاهزية إنتاجية غير مثبتة.

## 📬 التواصل

- **واتساب مباشر:** [0964982098](https://wa.me/963964982098)
- **ملف GitHub الشخصي:** https://github.com/zkwr1081-source
- **التواصل بخصوص المشروع والطلبات:** https://github.com/zkwr1081-source/bongo-platform/issues
- **مناقشات المجتمع:** https://github.com/zkwr1081-source/bongo-platform/discussions
- **البريد الإلكتروني:** [zkwr1081@gmail.com](mailto:zkwr1081@gmail.com)

