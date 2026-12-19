# خطة بدء التطوير

## نقطة البداية
نبدأ بمحرك محلي أحادي المضيف، لا بمنصة موزعة ولا بواجهة واسعة. الهدف إثبات دورة حياة المهمة وسلامة التنفيذ قبل التوسع.

## المسارات
- **A — Core contracts:** إكمال Goal/Agent/Run/Artifact/Evidence/Approval/Policy، أمثلة، versioning، وتحقق schema حقيقي.
- **B — Coordinator MVP:** CLI محلي، task registry، DAG validation، scheduler محدود التوازي، cancellation وtimeouts، وسجل أحداث.
- **C — Execution boundary:** Agent adapter تجريبي بقدرات ثابتة، subprocess مضبوط، workspace منفصل، no-network افتراضياً.
- **D — Verification:** Test runner مستقل، evidence records، diff review، secret scan، report generator.
- **E — Governance:** Approval broker، audit log، policy deny-by-default، وإثبات أن النموذج لا يمنح نفسه الصلاحيات.

## ترتيب التنفيذ
1. اعتماد ADR-0001 وADR-0002 على أساس نموذج أولي واختبارات.
2. تثبيت العقود والتحقق الكامل منها.
3. بناء state machine وDAG validator.
4. بناء event store واختبارات crash/recovery.
5. بناء scheduler دون تشغيل أوامر خارجية.
6. إضافة agent adapter محدود.
7. إضافة workspace isolation وpolicy enforcement.
8. إضافة verification/reporting.
9. مراجعة أمنية مستقلة قبل الاستخدام الفعلي.

## خارج أول نسخة
التوزيع متعدد الأجهزة، التنفيذ السحابي، النشر، الدمج التلقائي، إدارة مفاتيح الإنتاج، وواجهة ويب.
