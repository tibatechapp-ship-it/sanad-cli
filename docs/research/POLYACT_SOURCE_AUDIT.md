# سجل مراجعة المصدر المرجعي: PolyAct CLI

- المصدر: https://github.com/ringlochid/polyact-cli
- الإصدار الذي بدأ منه البحث: v0.177.6.
- حالة هذه الوثيقة: فحص أولي للملفات المرجعية، وليس تدقيقاً شاملاً لكل ملف أو تبعية.

## ما تحقق من المستودع

1. README يصف PolyAct بأنه وكيل برمجي يعمل على مهام متعددة بالتوازي.
2. README يذكر أن PolyAct عُدّل انطلاقاً من OpenAI Codex rust-v0.177.4.
3. README يشير إلى OpenAI Codex CLI كمصدر أساس، وإلى Pi لتوفير موفري نماذج إضافيين في مشغل npm.
4. LICENSE المعروض هو Apache License 2.0، ويتضمن إشعار Copyright 2025 OpenAI.
5. NOTICE يسجل OpenAI Codex وRatatui (MIT)، ويذكر أن بعض الحزم الأصلية تتضمن MPL 2.0 ومكونات MIT.
6. توجد ملفات UPSTREAM.md وSOURCE-NOTICES.tsv وMODIFIED-FILES.tsv في المستودع المرجعي، وهي مراجع أساسية لمراجعة النسب والتغييرات ومصادر الملفات.

## ما لا نعتبره محسوماً

- لم تتم مطابقة كل ملف موزع مع ملفه upstream.
- لم تُراجع كل ملفات NOTICE الأصلية لكل تبعية.
- لم تُحلل شجرة التبعيات كاملة ولا تراخيصها آلياً.
- لم يُحسم ما إذا كان SANAD سيعيد استخدام أي كود.
- لا يمنح هذا الفحص حق استخدام العلامات التجارية أو الإيحاء بالاعتماد أو الشراكة.

## شروط السماح بإعادة الاستخدام

قبل نقل أي ملف أو مقطع كود إلى SANAD:

1. تحديد المصدر والنسخة والالتزام upstream.
2. تسجيل المسار الأصلي والمسار الجديد ونوع التغيير.
3. مراجعة الترخيص والإشعارات الخاصة بالملف والتبعية.
4. الاحتفاظ بإشعارات حقوق النشر والترخيص المطلوبة.
5. إضافة إشعار واضح للملفات المعدلة حيث يقتضي الترخيص.
6. التحقق من أن المكوّن لا يحمل أسراراً أو بيانات أو إعدادات غير مناسبة.
7. توثيق القرار في سجل المكونات والـ SBOM.

## قرار SANAD الحالي

لا توجد ملفات شيفرة من PolyAct أو Codex منسوخة إلى SANAD في هذا التغيير. الاستفادة الحالية محصورة في دراسة المتطلبات والأنماط المعمارية مع الحفاظ على هوية مستقلة.

## المراجع

- https://github.com/ringlochid/polyact-cli/blob/main/README.md
- https://github.com/ringlochid/polyact-cli/blob/main/LICENSE
- https://github.com/ringlochid/polyact-cli/blob/main/NOTICE
- https://github.com/ringlochid/polyact-cli/blob/main/UPSTREAM.md
- https://github.com/ringlochid/polyact-cli/blob/main/SOURCE-NOTICES.tsv
- https://github.com/ringlochid/polyact-cli/blob/main/MODIFIED-FILES.tsv
- https://github.com/openai/codex
- https://github.com/earendil-works/pi
