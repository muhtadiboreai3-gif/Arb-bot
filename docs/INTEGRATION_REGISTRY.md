# سجل التكاملات وحالة الاتصال

هذا السجل يفرق بين **كود موجود فعلاً** و**موفر يحتاج مفتاحاً** و**مرجع بحث فقط**. وجود الاسم هنا لا يعني أن الحساب متصل أو أن الخدمة جرى اختبار اتصالها. يمكن استخراج تقرير آلي عبر:

```bash
python -c "from integration_registry import integration_report; import json; print(json.dumps(integration_report(), ensure_ascii=False, indent=2))"
```

## القواعد الثابتة

- Spot فقط، PAPER/قراءة فقط.
- لا أوامر شراء أو بيع، لا مفاتيح تداول، لا توقيع محفظة ولا تحويلات.
- لا تُستخدم بيانات أي مزود خارجي كإثبات فرصة؛ تمر كل المرشحات عبر مطابقة الأصل، دفتر أوامر/عمق، رسوم، انزلاق، غاز وحداثة البيانات.
- Gate مستبعدة.
- مفاتيح API تُحفظ في GitHub Actions Secrets أو متغيرات بيئة VPS، ولا تُكتب في ملفات الكود أو Git.

## موجود في المستودع

- CCXT لأسواق Spot العامة؛ BingX listings watcher؛ مراقبة إعلانات OKX وBybit.
- CoinGecko وDEXScreener وGeckoTerminal.
- GoPlus وHoneypot.is وTokenSniffer (قد يتطلب مفتاحاً).
- KyberSwap وOpenOcean وJupiter quote paths.
- CoinCarp discovery وBirdeye discovery (Birdeye يتطلب مفتاحاً عند تفعيل مساره).
- LBank public adapter وWebSocket market-data infrastructure.
- تسعة AI reviewers استشارية؛ يمكن توصيل كل دور بعنوان API ومفتاح ونموذج OpenAI-compatible مستقلين. لا تستطيع تعديل حساب الربح أو أهلية الفرصة أو التنفيذ. راجع `AI_AGENT_ADVISORY_SETUP.md`.

## موفرون اختياريون / مفاتيح

| الموفر | متغير البيئة المقترح | الحالة |
|---|---|---|
| Birdeye | `BIRDEYE_API_KEY` | يتطلب مفتاحاً؛ وجود المفتاح لا يثبت الاتصال |
| TokenSniffer | `TOKENSNIFFER_API_KEY` | يتطلب مفتاحاً/خطة حسب المنتج |
| Genesis Arbitrage | `GENESIS_API_KEY` | يحتاج اعتماد API رسمي وتأكيد schema |
| ArbitrageScanner | `ARBITRAGESCANNER_API_KEY` | منتج تجاري؛ لا نفترض وجود API ضمن الاشتراك |
| 1inch | `ONEINCH_API_KEY` | موصل /quote للقراءة فقط موجود؛ يتطلب مفتاحاً واختبار اتصال منفصلاً |
| 0x | `ZEROX_API_KEY` | موصل /price التقديري للقراءة فقط موجود؛ يتطلب مفتاحاً واختبار اتصال منفصلاً |

## إعداد وكلاء الذكاء الاصطناعي

توجد تسعة أدوار مراجعة في `ai_review.py`، مع إعداد اختياري لكل دور عبر `AI_<ROLE>_API_URL` و`AI_<ROLE>_API_KEY` و`AI_<ROLE>_MODEL`، وخيار OpenRouter مشترك. هذا لا يدمج runtimes خارجية مثل ElizaOS أو Olas أو Virtuals؛ تلك الأطر لا تُحمّل في ماسح PAPER لأنها قد تتطلب صلاحيات مستقلة. التفاصيل في `AI_AGENT_ADVISORY_SETUP.md`.

## موصلات عروض الأسعار المضافة

- Odos: طلب POST إلى `/sor/quote/v2` مع chainId وعناوين الرموز ومقدار الإدخال؛ لا يُطلب `assemble` ولا calldata. تفعيل اختياري عبر `ODOS_ENABLED=1` (معطّل افتراضياً).
- Velora: طلب GET إلى `/prices` مع network وsrc/dest decimals وamount؛ لا يُطلب transaction/build. تفعيل اختياري عبر `VELORA_ENABLED=1` (معطّل افتراضياً).
- لا تعتبر هذه الأسعار تعبئة مؤكدة؛ يجب استمرار فحوص دفتر الأوامر والعمق والرسوم والغاز والانزلاق والتحديث.

## مراجع بحث وليست تكاملات تشغيلية

Hummingbot، P2P.Army، SpreadScan، DexCexRadar، VoltArb، ElizaOS، Olas/Autonolas، Virtuals، Griffain، Wayfinder، SuperBots، Pionex، Cryptohopper، HaasOnline، Bitsgap، 3Commas ومشاريع GitHub المذكورة في `RESEARCH_SOURCES.md`.

لا ننسخ قواعد بيانات خاصة أو نكشط خدمات خلف تسجيل دخول، ولا ندمج runtimes قادرة على التداول. أي موصل جديد يحتاج توثيق API رسمي، schema ثابتاً، حدود معدل، اختبارات mock، وفحص ترخيص/أمان قبل تفعيله.

## الشبكات

توجد تغطية EVM/Solana متفاوتة حسب كل مزود. لا تعني إضافة اسم شبكة أنها مدعومة على كل منصة أو مزود. Tron وTON وSui تبقى غير مؤكدة حتى يتوفر quote route عام موثق، ومطابقة أصل، واختبارات. لا نعلن مساراً مؤكداً لمجرد العثور على عقد أو سعر. أُضيفت مقارنة 1inch و0x عبر endpoints غير تنفيذية فقط؛ 0x /price سعر إرشادي وليس تعبئة مؤكدة.

## ما الذي لا يفعله هذا السجل؟

لا يشغّل المسح، ولا يتصل بمزود خارجي، ولا يرسل Telegram. حالة `configured_not_connectivity_tested` تعني فقط أن متغير المفتاح موجود، وليس أن المفتاح صالح أو أن API متاح.
