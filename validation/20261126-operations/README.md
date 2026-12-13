# جولة واجهات التشغيل — 26 نوفمبر 2026

المصدر 0.5.0. تحقق محلي بحالة مؤقتة مستقلة دون بيانات العميل الفعلية.

## المنجز

- VHM → Server Status → Background Job Queue / Account Resources & Sync.
- VHM → Resellers → Reseller & User Manager: تخصيص الأرصدة.
- VHM → Packages → Assign Package to Account: اختيار pool الموزع.
- Vpanel → Jobs & Operations / Resources & Sync: متابعة العمليات وقياس الملفات.

## الأدلة

- pytest: 89 passed، تحذير deprecation سابق واحد؛ 3 اختبارات عقود جديدة في tests/test_console_workflows.py.
- node --check: hosting-operations.js وapp.js وvhm.js وconsoles.js.
- browser: تخصيص 100 MiB و3 حسابات؛ حجز 50 MiB لحساب؛ إلغاء مهمة واحدة؛ رفض رصيد 49 MiB؛ إعادة تحميل تثبت حفظ 100؛ قراءة 18 بايت في Vpanel؛ حساب بلا باقة.
- SQLite مستقل: integrity_check=ok؛ accounts_used=1؛ disk_mb_allocated=50؛ disk_bytes_used=18؛ cancelled للحساب المستهدف وqueued للآخر.
- 38 بصمة ملفات قائمة قبل/بعد متطابقة. لا تعديل app.py أو migrations أو وحدات Antigravity.

## الصور

- vpanel-resources-full.jpg: الحصة وقياس الملفات وحالة التزامن.
- vhm-allocation-full.jpg: رصيد الموزع والمحجوز ونموذج الحفظ.
- صور viewport إضافية: vpanel-jobs.jpg وvpanel-resources.jpg وvhm-allocation.jpg.

تشير الصور والحالة إلى fixture اصطناعي فقط. لا تضمن هذه الجولة تشغيل DNS/mail/Linux أو quotas نظام التشغيل، ولا تشغيل worker تلقائيًا. اختبار worker في pytest تنفيذ مباشر؛ المتصفح اختبر العرض والإلغاء. لا خادم مشترك أُعيد تشغيله ولا نشر بعيد.
