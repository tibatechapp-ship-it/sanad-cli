# استراتيجية الاختبار

## المستويات
1. Schema: أمثلة صحيحة وخاطئة وحدود الحقول والإصدارات.
2. Unit: انتقالات الحالة، DAG، policy، redaction، idempotency.
3. Integration: scheduler مع adapters وevent store.
4. Fault injection: timeout، kill، disk full، crash، malformed output.
5. Security: prompt injection، path traversal، symlink، تسرب أسرار، تصعيد صلاحيات.
6. Concurrency: race conditions، duplicate delivery، cancellation.
7. Compatibility: إصدارات العقود والإعدادات.
8. End-to-end: من Goal إلى report مع أدلة.

## بوابات القبول
- لكل انتقال حالة اختبار إيجابي وسلبي.
- كل حد موارد يختبر عند الحد وفوقه.
- فشل policy يمنع التنفيذ ولا يمر كتحذير.
- كل نتيجة مرتبطة بـ run_id وcommit SHA والبيئة.
- لا اختبار يعتمد على خدمة خارجية دون mock أو عقد اختبار مضبوط.
- لا تخفِ الاختبارات غير المستقرة بإعادة محاولة صامتة.

اعرض عدد الاختبارات والنجاح والفشل والتخطي وإصدار Python والنظام والالتزام. لا تقل "كل الاختبارات" إن كان التشغيل جزئياً.
