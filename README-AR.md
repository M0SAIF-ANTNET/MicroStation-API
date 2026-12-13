# cadai — من كلام المهندس لملف رسم على MicroStation V8i

الفكرة: المهندس يكتب المطلوب بالعربي أو الإنجليزي، والبرنامج يحوّله لخطة رسم JSON متحقق منها، وبعدها
ماكرو VBA بيرسم جوّه MicroStation V8i ويرجّع ملف `result.dgn`. كل حاجة بتشتغل على الجهاز نفسه: مفيش سحابة،
مفيش تليمتري، ومفيش رجوع لموديل أونلاين لو الموديل المحلي مش شغّال.

## ١. التجربة من غير CAD (دقايق)

محتاج Python 3.10 أو أحدث بس، من غير أي `pip install`:

```powershell
python -m cadai.cli selftest
python -m cadai.cli plan --prompt "مستطيل 100x60 في (0,0)" --units mm
python -m cadai.cli run  --prompt "مستطيل 100x60 في (0,0)" --units mm --backend dxf
python -m cadai.cli serve
```

`selftest` بيرسم مستطيل بـSVG وبـDXF في فولدر مؤقت ويتأكد إن الشبكة الخارجة مقفولة.
`serve` بيفتح صفحة للمهندسين على `http://127.0.0.1:8765/` فيها خانة طلب ومعاينة الرسمة وتنزيل الملف.

## ٢. التشغيل على V8i

1. انسخ `config/cadai.config.example.json` لـ`config/cadai.config.json`، وظبّط:
   `paths.seed` (ملف DGN فاضي 2D)، `backend.microstation_v8i.exe` (مسار `ustation.exe`)،
   و`backend.microstation_v8i.mvba` (مسار `CadBridge.mvba`).
2. جوّه V8i: **Utilities > Macro > Project Manager**، اعمل مشروع `CadBridge.mvba`، ومن
   **File > Import File** استورد `microstation-v8i/vba-macros/CadBridgeMain.bas`، بعدها
   **Debug > Compile** واحفظ. الاستيراد مرة واحدة بس.
3. فعّل **Execute Startup Script**، وفعّل **Workspace > Preferences > Operation >
   Automatically Save Design Changes**.
4. اتأكد إن كل حاجة جاهزة: `python -m cadai.cli doctor`
5. جرّب: `python -m cadai.cli run --prompt "مستطيل 100x60 في (0,0)" --units mm --backend microstation_v8i`

## ٣. إيه اللي بيحصل في كل وظيفة

- الوظيفة بتاخد فولدر خاص `jobs/<job-id>/` فيه الطلب والخطة و`plan.dat` والمعاينة واللوج.
- الماكرو بيقرأ الخطة كلها الأول ويتحقق منها، وبعدين يرسم، وبعدين يحفظ ويكتب `status.txt`.
- Python بيفتح الملف تاني قراءة فقط، والماكرو بيعدّ العناصر ويحسب الحدود ويكتب `verified.txt`.
- `result.dgn` مبيطلعش غير لما العدّ والحدود يطابقوا الخطة. أي خطوة ناقصة = الوظيفة تفشل، مش تطلع ملف ناقص.
- الملف الأصلي (الـseed) مش بيتعدّل: كل وظيفة بتشتغل على نسخة `work.dgn`.

## ٤. المشاريع القديمة

الوظائف الناجحة بتتسجّل تلقائيًا في فهرس محلي، والمخطّط بيشوف أقرب رسومات قديمة كأمثلة. ده **بحث**
(retrieval) مش تدريب موديل: مفيش تدريب، ومفيش داتا بتطلع من الجهاز، واللوج بيقول استخدم أنهي مثال.
تخزين الشركة بيتركّب كـadapter: ملف SQLite محلي، أو فولدر على شبكة داخلية (`dir://...`)، وأي رابط
أونلاين بيترفض.

## ٥. مشروع كامل من فولدر

```bash
python -m cadai.cli intake --root site=~/projects/pump-room --out intake/pump-room
python -m cadai.cli project --intake intake/pump-room --backend dxf
```

القراءة بتتم من الفولدرات المسموح بيها بس: مفيش symlinks بتتتبع، والملفات المخفية وفولدرات
`node_modules` و`.git` بتتخطى، وكل ملف ليه حد للحجم. كل رقم أو شرط بيتسجل مع اسم الملف ورقم السطر
اللي جه منه. ملفات PDF وDOCX وDWG بتتكتب في التقرير إنها اتشافت بس مبتتقريش.

المشروع بيتقسم لأجزاء (sections)، كل جزء بيتخطط ويتحقق لوحده، وبعدين بيتجمع على شيت واحد. الأجزاء
بتتحرك مكانها بس — **مفيش تصغير ولا تكبير**، عشان المقاسات تفضل زي ما هي. أي جزء مش قادر يترسم
بيتكتب سببه بوضوح، والباقي بيكمل. التفاصيل في `docs/intake.md` و`docs/project-orchestration.md`.

## ٦. التعلم من مشاريع أوبن سورس

في كتالوج جاهز فيه مشاريع حقيقية (ezdxf, LibreCAD, FreeCAD, OpenSCAD, CadQuery, OCCT, SVG 2) مع
الرخصة والرابط وملاحظات قصيرة إيه اللي نتعلمه منها. اللي تختاره بيتحوّل لـ«أعراف» في سياق المخطط:
ملاحظات من غير أي مقاسات عن الطبقات وترتيب DXF والوحدات. مفيش تدريب موديل ومفيش نسخ كود.

```bash
python -m cadai.cli learn --query "dxf layers"
python -m cadai.cli project --intake intake/pump-room --learning ezdxf,svg2
```

## ٧. مزوّد أونلاين اختياري (مقفول افتراضيًا)

وضع الشركة أوفلاين دايمًا. في وضع منفصل للتجارب (public demo) لداتا عامة أو صناعية بس، وبيحتاج
تلات شروط: `online.mode = public_demo`، وهوست https موجود في `online.allowed_hosts`، وموافقة صريحة
على payload واحد بالظبط بالـSHA-256. أي ملف شركة في السياق بيرفض الطلب قبل ما الـpayload يتكوّن.
المفاتيح بتتقرأ من متغير بيئة ومبتتكتبش في أي job أو log أو payload.
التفاصيل في `docs/online-provider.md`.

## ٧.١ خطأ 400 من الموديل المحلي

لو الموديل المحلي رجّع 400، شغّل:

```bash
python3 -m cadai.cli probe --model qwen2.5-coder:7b
```

الرد بيقول أي صيغة مخطط السيرفر قبلها، وكلام السيرفر نفسه عند الرفض. سبب شائع: شرطة مهرّبة `\-` جوه قوس النمط؛ الحل إنها تكون في آخر القوس. النسخة دي بتجرب صيغة بديلة تلقائيًا، والفحص في بايثون ما اتغيرش.
التفاصيل في `PATCH-NOTES-AR.md` و`docs/model-400-troubleshooting.md`.

## ٨. حالة الاختبار

اتجرّب أوفلاين: ١٣٦ اختبار Python، وتقييم ١٠ أمثلة، وإخراج SVG وDXF، ودورة حياة الوظيفة، والـAPI،
وبروتوكول الإيصالات على محطة وهمية، وقفل الشبكة، ودورة حياة المشروع، وبوابة الأونلاين بترانسپورت وهمي. **لم يُجرّب:** ترجمة ماكرو VBA، والرسم والحفظ
وإعادة القراءة على V8i حقيقي، و`EXIT`، وإنشاء المستويات (Levels)، والنص العربي جوّه DGN، وموديل محلي حقيقي، ومزوّد أونلاين حقيقي.
اعتبر أول كام رسمة اختبار قبول على نسختكم، مش إنتاج.
