# Changelog

## [0.2.0](https://github.com/davidski/quicken-exporter/compare/v0.1.0...v0.2.0) (2026-12-13)


### ⚠ BREAKING CHANGES

* budget_analytics.category_status changes for existing rows: budget group rows become budget_group, and rows whose handle collided with another namespace now resolve by their stored kind.
* banking_account_balance_periods has no NULL-dated row; a date before an account's first transaction matches no row.
* a query without ORDER BY no longer returns transactions newest-first or categories and tags by name, and category and tag ids are no longer in name order.
* the columns above are renamed and metadata no longer has extract_date; queries must use the new names and export_date.
* accounts.account_type is NULL instead of a placeholder for an account the catalog does not type, and the account type Bank is gone. An export with an undated or amountless register or download row, an unknown scheduled amount type or an unknown native account type now fails.
* security_prices has no id column; its primary key is (security_id, price_date). budgets, security_prices and the investment balance-period tables have no rowid.
* schema_version 49 changes budgets.year and month to the calendar month for budgets that do not start in January, and adds a NOT NULL budgets.fiscal_year column.
* schema_version 48 removes report_component_setting_words, report_filter_header_words and unknown report_filter_groups rows, and filter group 9 has semantic_kind 'tag'.
* scheduled_transactions.reminder_lead_days is renamed to lead_days; schema_version 47.
* those columns are gone from reports, report_components and report_readable (schema 46).
* exports without saved reports now contain empty report tables and write schema_version 46.
* transactions.qdb_record_type and fi_transactions.qdb_record_type are removed (schema 45/46).
* schema_version 45 (46 with saved reports), QHI 11. metadata no longer has source_format, security_price_source or account_*_source keys.

### Features

* add --format tsv|csv|xlsx to saved-report reproduction ([fcfc268](https://github.com/davidski/quicken-exporter/commit/fcfc268d6a3488f4c2d9319239dd5df8e9cc1dbe))
* add --format tsv|csv|xlsx to saved-report reproduction ([fcfdca8](https://github.com/davidski/quicken-exporter/commit/fcfdca84c5debf61ad2db54faf1fef6850dc8318))
* add CSV BOM, Excel dates and report-named sheets to report output ([65ba57a](https://github.com/davidski/quicken-exporter/commit/65ba57aeb4f5e02b5c5d477416068393d8c91131))
* add id foreign keys beside the tag, transfer account and security names ([81b2604](https://github.com/davidski/quicken-exporter/commit/81b2604e1d363e3626576ea4f732a6d1fab53ba5))
* add NOT NULL and CHECK constraints the data already meets ([4704891](https://github.com/davidski/quicken-exporter/commit/4704891079fbacf1644ae656d156743031279bf8))
* drop constant qdb_record_type column ([ec1993c](https://github.com/davidski/quicken-exporter/commit/ec1993c4f291d390d1d0a6d7a501a03723cf6197))
* drop constant source metadata keys ([13ad1c8](https://github.com/davidski/quicken-exporter/commit/13ad1c8493eb5c16f66b7fb209c1e4494447f187))
* drop the NULL-dated banking opening row and key the table ([4dca376](https://github.com/davidski/quicken-exporter/commit/4dca376b1b75f889c1e9afaa1b96fb7a648735ea))
* drop undecoded report columns ([36d86ce](https://github.com/davidski/quicken-exporter/commit/36d86ce68931560203f333cc031867e4cc08e4d3))
* export account classifications, tax status and credit limits ([3f985e0](https://github.com/davidski/quicken-exporter/commit/3f985e0e4651761b5d22785e22b5727976fa757c))
* export account subtypes, IRA designations, tax status and credit limits ([29ae426](https://github.com/davidski/quicken-exporter/commit/29ae4261f96cf9228c2cf4f150b28dfd1fb76e0c))
* export paycheck definitions ([fcc38ce](https://github.com/davidski/quicken-exporter/commit/fcc38ce65d762f59d3c8c99c4e9b8820065032fd))
* export paycheck definitions ([9196a51](https://github.com/davidski/quicken-exporter/commit/9196a513114f5c9efc4ac09157ba81a034c3e12a))
* export transaction notes, flags and attachments ([017582f](https://github.com/davidski/quicken-exporter/commit/017582f809b5015bb636cfe20e80d7de20b56a83))
* export transaction notes, flags and attachments ([3c4036d](https://github.com/davidski/quicken-exporter/commit/3c4036d89bf40350c6a75f27a02772fac9a3f600))
* fail the export when a foreign key points at a missing row ([970a4fb](https://github.com/davidski/quicken-exporter/commit/970a4fbeb3d6d36ae67bc650f9a62fbfa14f297e))
* key price, budget and investment period tables WITHOUT ROWID ([eed088e](https://github.com/davidski/quicken-exporter/commit/eed088ef5fb69c0e96bdd6a7b84cfc019a410cf0))
* make account and category QDB handles unique ([2cd97f6](https://github.com/davidski/quicken-exporter/commit/2cd97f657afbc8be09d108a19640790212c806bf))
* pass cents through the views and add numeric share columns ([3ed3601](https://github.com/davidski/quicken-exporter/commit/3ed360124101c05cefec8adec98efbdc9cff4ea9))
* publish a rolling dev bundle from main ([1cf781a](https://github.com/davidski/quicken-exporter/commit/1cf781a13103109b7cf41cdf8a3bd582b9ece423))
* publish a rolling dev bundle from main ([c0d03d8](https://github.com/davidski/quicken-exporter/commit/c0d03d873137801eb2dbfbcb5062bb8eda1d1259))
* record whether a schedule reminds or auto-enters ([b204043](https://github.com/davidski/quicken-exporter/commit/b20404326d265dd2c64c36fb94563d7605bfd937))
* rename misleading columns and drop the extract_date key ([35ff9e3](https://github.com/davidski/quicken-exporter/commit/35ff9e39501a97da0b997b3d83ffd32a1b7db7a7))
* reproduce reports from decoded columns and drop raw report words ([d89a344](https://github.com/davidski/quicken-exporter/commit/d89a344f2f2eb15811a1a99bc6206ee589bf52f6)), closes [#61](https://github.com/davidski/quicken-exporter/issues/61)
* resolve budget targets by their stored target kind ([83a0da6](https://github.com/davidski/quicken-exporter/commit/83a0da6017783758fa2c251328d45ae609fed3fe))
* run ANALYZE at the end of the export ([e0e37ee](https://github.com/davidski/quicken-exporter/commit/e0e37eed7d8627989e74d141f373acb51c7ab447))
* **sqlite:** add numeric and cents columns for FI and stored amounts ([04bbd03](https://github.com/davidski/quicken-exporter/commit/04bbd03b80cec9eae7bce35afc3ff2957865ea85))
* **sqlite:** make every export table STRICT ([f6944f7](https://github.com/davidski/quicken-exporter/commit/f6944f78483001781534192c0f6aa9344357dbb9))
* **sqlite:** make transactions.account_id NOT NULL ([4d576ea](https://github.com/davidski/quicken-exporter/commit/4d576eaf3327cd4d220803193fe82d577818ceaf))
* **sqlite:** STRICT tables, stricter values, exact investment cents ([fe58a39](https://github.com/davidski/quicken-exporter/commit/fe58a39dbed3f258124f0019e95472817b587293))
* stop keeping a rollback copy when installing a bundle ([fad1508](https://github.com/davidski/quicken-exporter/commit/fad1508c2892aa2fff9b536ff7d2f5e37924db77))
* stop keeping a rollback copy when installing a bundle ([63f6152](https://github.com/davidski/quicken-exporter/commit/63f6152dbda5e0e97636f4e11ebb636aabc1a62b))
* stop rewriting tables to fake a default row order ([d665e3b](https://github.com/davidski/quicken-exporter/commit/d665e3bc92449a3bdc78a28cbbb70d5b2c38c285))
* use one schema_version for every export ([651f00a](https://github.com/davidski/quicken-exporter/commit/651f00a5486cfa195ad8ac2f6faae45b20067d50))


### Bug Fixes

* compute budget rollup amounts as Quicken displays them ([cc3419f](https://github.com/davidski/quicken-exporter/commit/cc3419f42e4a4aca7595bb8c23c8ffb0dcbd516f))
* compute budget rollup amounts as Quicken displays them ([d21ba1e](https://github.com/davidski/quicken-exporter/commit/d21ba1e129503b680933f73e87f3ba3fd8a968c0)), closes [#76](https://github.com/davidski/quicken-exporter/issues/76)
* export from a temporary snapshot so the source QDF is never written ([e0ad572](https://github.com/davidski/quicken-exporter/commit/e0ad572d30ce356b7c449fbf41d8cd111088dea4))
* export from a temporary snapshot so the source QDF is never written ([5610f89](https://github.com/davidski/quicken-exporter/commit/5610f89095aecd809058dbdec96dd98c6f628789))
* fail on unknown values only for rows that reach the export ([9735da2](https://github.com/davidski/quicken-exporter/commit/9735da255d8bd3abcbdaa516a28834097b1da2a6))
* keep catalog-only accounts so budget transfers to them resolve ([f6d4aab](https://github.com/davidski/quicken-exporter/commit/f6d4aabc773ce522a8b57b4cfbf5a14d78103a2d))
* keep catalog-only accounts so budget transfers to them resolve ([9108f67](https://github.com/davidski/quicken-exporter/commit/9108f67f67fe6ff11aeccceda8a2599393a25e3f)), closes [#75](https://github.com/davidski/quicken-exporter/issues/75)
* keep rollback folder names unique within a second ([f580fd2](https://github.com/davidski/quicken-exporter/commit/f580fd2bf4498e936f2ac3032798e802365dba30))
* key paychecks on the paycheck ID that budgets reference ([01b54c6](https://github.com/davidski/quicken-exporter/commit/01b54c67e54b39084da5ff929b13ca9e18883947))
* link transfers after investment transfer accounts are known ([918af6e](https://github.com/davidski/quicken-exporter/commit/918af6e4c953478751c78212a87a7acfd75b5013))
* link transfers after investment transfer accounts are known ([2dc5d53](https://github.com/davidski/quicken-exporter/commit/2dc5d536a3f2ddb4283def436d95393e1f8db36f))
* map budget slots to calendar months for non-January budgets ([f810a6b](https://github.com/davidski/quicken-exporter/commit/f810a6b63d10041c5744a225e954cc412e04ae08)), closes [#59](https://github.com/davidski/quicken-exporter/issues/59)
* preserve scheduled paycheck deposit method ([369b7bb](https://github.com/davidski/quicken-exporter/commit/369b7bb5a4f36d12e5eb689c6c2b0a571c2bf4b5))
* ship the paycheck module in the Windows bundle ([cb9d0b4](https://github.com/davidski/quicken-exporter/commit/cb9d0b4db7b1959d09dd8f4d1c51949b84b0fabb))
* **sqlite:** make investment values add up in cents ([08caf51](https://github.com/davidski/quicken-exporter/commit/08caf514ffe491b29b69c2499b6ac8575d7867af))
* **sqlite:** reject NaN and infinite money and quantity values ([c095d95](https://github.com/davidski/quicken-exporter/commit/c095d955f6bc107e7a19e99cb00e81c9b2118d51))
* treat a prefix-only QPH stream as zero prices ([2d6938e](https://github.com/davidski/quicken-exporter/commit/2d6938e609b23d38870cf3060cd7d886899943ae))
* treat a prefix-only QPH stream as zero prices ([c45fc29](https://github.com/davidski/quicken-exporter/commit/c45fc290e11638c812a77b9969d77374a8303648))


### Performance Improvements

* avoid quadratic price-date rebuild in investment balance periods ([57de0d5](https://github.com/davidski/quicken-exporter/commit/57de0d55be080812c4ca371d9943f489cc841c54))
* avoid quadratic price-date rebuild in investment balance periods ([e9755d7](https://github.com/davidski/quicken-exporter/commit/e9755d76ca80e117d9634ec9f8198555ccd050dc))


### Documentation

* clarify README export guidance ([b3e37f5](https://github.com/davidski/quicken-exporter/commit/b3e37f5295ce8a65d6c6ad4a0f88fd51eb7b67d9))
* clarify README export guidance ([14ade65](https://github.com/davidski/quicken-exporter/commit/14ade652de0b5518ddbbf69658b98e47c2622e7a))
* clarify user and maintainer release flows ([80404c7](https://github.com/davidski/quicken-exporter/commit/80404c72eef093981924e2cbcfa3f5da4145b257))
* clarify user and maintainer release flows ([8723329](https://github.com/davidski/quicken-exporter/commit/8723329477fafad74a26db1e3b60ac572b77cf91))
* link the QDF format reference ([6b1abe7](https://github.com/davidski/quicken-exporter/commit/6b1abe79585a14a4f7675524e77f7f27c7506a20))
* link the QDF format reference ([3d1c2bb](https://github.com/davidski/quicken-exporter/commit/3d1c2bbb260e800e5528075ac770f2a490a340a6))
* lint Markdown with rumdl and tighten the query skill ([111efc7](https://github.com/davidski/quicken-exporter/commit/111efc7653a38370eb4581503a5caaf40667786e))
* lint Markdown with rumdl and tighten the query skill ([3337659](https://github.com/davidski/quicken-exporter/commit/33376597bfe38c832b2bf937c23f1ca13f033aa8))
* note calendar and fiscal-year budget support in README ([453aba1](https://github.com/davidski/quicken-exporter/commit/453aba13afea1a581276ffe1c703eb0306cc0c4e))

## 0.1.0 (2026-12-11)


### ⚠ BREAKING CHANGES

* `--format qif` is removed and .qif sources are rejected. Export a native QDF extraction on Windows (Export-QdfFinancial.ps1) and pass its extraction directory instead.

### Features

* add Quicken exporter skill plugin manifest ([ce95b85](https://github.com/davidski/quicken-exporter/commit/ce95b855b3157fd44701efb06993343c285a9f90))
* export Quicken scheduled transactions ([#8](https://github.com/davidski/quicken-exporter/issues/8)) ([229225f](https://github.com/davidski/quicken-exporter/commit/229225ff950c1a09279732c0839db38d7ce6aa55))
* **export:** enforce enumerated text values with CHECK constraints ([a989794](https://github.com/davidski/quicken-exporter/commit/a98979440fc3172ea265168bd4f90d28c6257752))
* **export:** link categories by id with a parent hierarchy ([99a3a52](https://github.com/davidski/quicken-exporter/commit/99a3a52d198a6396ffd478b9469660a3214cb665))
* **export:** link scheduled transactions to category ids ([a50d9d1](https://github.com/davidski/quicken-exporter/commit/a50d9d1d47c3e5ca374650420c8339247678f1b5))
* **export:** pair transfer legs by Quicken's register transfer ref ([3dbb31f](https://github.com/davidski/quicken-exporter/commit/3dbb31fde33428481eda8d181698bdc816106313))
* **export:** record source_as_of and export_date in metadata ([74a2dd5](https://github.com/davidski/quicken-exporter/commit/74a2dd5d10e17af98d1d599f15b1d23b0146a107))
* **qdb:** add category_status to budget_analytics ([b3392a1](https://github.com/davidski/quicken-exporter/commit/b3392a15477d833ce949566a83cfb0483ce652e4)), closes [#27](https://github.com/davidski/quicken-exporter/issues/27)
* **schema:** add integer *_cents generated columns for money ([ff09ee1](https://github.com/davidski/quicken-exporter/commit/ff09ee118ac7ee063806863d461bafb40f0f80b7))
* **schema:** bump schema version to 41 (42 with saved reports) ([e5dd0d2](https://github.com/davidski/quicken-exporter/commit/e5dd0d2126e77427831e6afe909f45c4e15d8e72))
* **skill:** add agent metadata and cache helper test ([efd6b40](https://github.com/davidski/quicken-exporter/commit/efd6b40ae2c07e1cf866da9bd99740ab55568a7f))
* **sqlite:** link transfer split lines to their other leg ([71e2a28](https://github.com/davidski/quicken-exporter/commit/71e2a28eab04548294b1374af5e768d5711c5ca7)), closes [#34](https://github.com/davidski/quicken-exporter/issues/34)
* **windows:** install the export bundle from a GitHub release ([fdcbf2e](https://github.com/davidski/quicken-exporter/commit/fdcbf2eced33ba805fedb79ecc94665d41e34e93))


### Bug Fixes

* **budgets:** attribute group-sentinel budget lines to their parent category ([cf6e4f0](https://github.com/davidski/quicken-exporter/commit/cf6e4f0c729f87fc38806112e3cf0e67e9a68f03))
* **export:** keep full precision for StkSplit ratios; note cents columns need schema 41 ([9fbeda9](https://github.com/davidski/quicken-exporter/commit/9fbeda9efb15ad19245aa51c4d7c01c48b200eee))
* **export:** remove internal accounts' rows with the accounts ([8f9f9bc](https://github.com/davidski/quicken-exporter/commit/8f9f9bc91be03d0d00500a0fdda67bbb81b17855))
* **export:** stop exporting the --Split-- marker as a category ([91f18b1](https://github.com/davidski/quicken-exporter/commit/91f18b13c7c122070f9089fa548b5329b4fb492e))
* **export:** write money, shares and prices at a fixed decimal scale ([05c7362](https://github.com/davidski/quicken-exporter/commit/05c7362666bf01acea6e6df8b3bdd03b9d29afbe))
* **extractor:** write full security names to qdb-securities.tsv ([50442cb](https://github.com/davidski/quicken-exporter/commit/50442cb7d53969441add73e4250e22b7d45cf748))
* name skills group after author ([0b41a8f](https://github.com/davidski/quicken-exporter/commit/0b41a8f28448100ffc67c4fc586b8b3b853ce5c7))
* **password:** allow qdb.dll 27.1.68.31 or newer via builder signature scan ([#13](https://github.com/davidski/quicken-exporter/issues/13)) ([ea77b6c](https://github.com/davidski/quicken-exporter/commit/ea77b6c2fc30f86175e7c461689ca98422d0a898)), closes [#11](https://github.com/davidski/quicken-exporter/issues/11)
* **qdb:** bump schema to 38 and tighten budget status tests per review ([49c0fb9](https://github.com/davidski/quicken-exporter/commit/49c0fb9b7b8d58a6dc4854855ff1f1ebff90378f))
* **qdb:** export Bought, SoldX and Removed amounts as negative ([214e1d3](https://github.com/davidski/quicken-exporter/commit/214e1d3d8c0486acbe85b5e35db477a1a921bdc6)), closes [#32](https://github.com/davidski/quicken-exporter/issues/32)
* **qdb:** export investment commission from register offset 0xAB ([210127a](https://github.com/davidski/quicken-exporter/commit/210127af3747a43b907223d422c7d1948e49a891)), closes [#22](https://github.com/davidski/quicken-exporter/issues/22)
* **qdb:** export register and split tag assignments ([4a11829](https://github.com/davidski/quicken-exporter/commit/4a118290b196718bfadd442b3e39f75cf2b96eb2)), closes [#17](https://github.com/davidski/quicken-exporter/issues/17)
* **qdb:** name investment transfers from the other account's leg ([8fa0442](https://github.com/davidski/quicken-exporter/commit/8fa04425e69951602518a12745d3fee1a571559e)), closes [#23](https://github.com/davidski/quicken-exporter/issues/23)
* **qdb:** read a split's second reference as a transfer only when it is an account ([63bd439](https://github.com/davidski/quicken-exporter/commit/63bd4399af52c624e05398ef2f3c8df29df5a358))
* **qdb:** read register number codes from the 0xf7 body ([daa55c0](https://github.com/davidski/quicken-exporter/commit/daa55c0aba44baec7f0ca2a50effe36751b8e79d)), closes [#21](https://github.com/davidski/quicken-exporter/issues/21)
* **qdb:** recount investment metadata after internal-account exclusion ([dcbf087](https://github.com/davidski/quicken-exporter/commit/dcbf087ab876dcb222dec8044c918e2f22689d70)), closes [#20](https://github.com/davidski/quicken-exporter/issues/20)
* **qdb:** recover full security names from type 0xf2 ([ee6f62e](https://github.com/davidski/quicken-exporter/commit/ee6f62e21b78725d30fb7dee636bd8f615bda0cc))
* **qhi:** read records at the start of each 1024-byte page ([#10](https://github.com/davidski/quicken-exporter/issues/10)) ([22aa669](https://github.com/davidski/quicken-exporter/commit/22aa66922ea678b9412315b2fb070e2e24100f1d))
* **qph:** walk price-history series list and keep whole-number prices ([c54806d](https://github.com/davidski/quicken-exporter/commit/c54806d1acce205a9170973d3ae7782cb5851ad2))
* **schema:** drop QIF-era cleared codes from CHECK constraints ([90c9368](https://github.com/davidski/quicken-exporter/commit/90c9368fde9eaab654dfa75d3ce9c21d61180eaf))
* **schema:** make qdb_register_ref unique ([632b8ae](https://github.com/davidski/quicken-exporter/commit/632b8ae7271ddf8dc7066bf137288d466021cc01))
* set qaccess's database handle with ACCT_SetHQDB and fail on empty sidecars ([67aa037](https://github.com/davidski/quicken-exporter/commit/67aa0373eec9f666e16324fbf257c82f2a0b9953))
* **sqlite:** tighten split transfer pairing and docs per review ([2dda1a8](https://github.com/davidski/quicken-exporter/commit/2dda1a82c3de8ce85a131af10db1c205f861a218))
* stop hardcoding a budget name for budget reports ([c88a2cb](https://github.com/davidski/quicken-exporter/commit/c88a2cb05e21304494b8d7124f61464df250aed8))
* **windows:** tolerate empty QDB tables, fail clearly on unsupported types ([2d6b606](https://github.com/davidski/quicken-exporter/commit/2d6b60658abd32552c2417807ecc2e081a04318c)), closes [#4](https://github.com/davidski/quicken-exporter/issues/4)


### Documentation

* describe Windows extraction directory files and exit codes ([6d83ba1](https://github.com/davidski/quicken-exporter/commit/6d83ba1060b439b2b44812a04c2208abec71b1a1))
* document development checks and skill install via pnpx skills ([bd4e93e](https://github.com/davidski/quicken-exporter/commit/bd4e93e3a7287ff27d66f3c4a97418c48b5429e8))
* document financial and QHI SQLite schemas ([#7](https://github.com/davidski/quicken-exporter/issues/7)) ([651de09](https://github.com/davidski/quicken-exporter/commit/651de09a3a90b8cf46af1242f95f5d9183e95bb5))
* drop private project name from decoder comments ([d0a139c](https://github.com/davidski/quicken-exporter/commit/d0a139c8b3abba80f3962777d441b82e263da6b1))
* **readme:** install all bundled skills ([0127959](https://github.com/davidski/quicken-exporter/commit/012795939a1bc299b65c0bb5d3d5e56b2182f560))
* **schema:** exclude split transfer legs from spending example ([82a8dad](https://github.com/davidski/quicken-exporter/commit/82a8daded6a56be0426535fb530d21993d9e6c32))
* **schema:** state banking balance periods cover Bank/Banking/Cash only ([79acc20](https://github.com/davidski/quicken-exporter/commit/79acc20c244c1e9ad00724ce8a7250d5652cb0da))
* Simplify the README, removing some sloppy text ([9fd09f4](https://github.com/davidski/quicken-exporter/commit/9fd09f4f96f10fcd8c52c47db35083f1ce635fec))
* **skill:** address review on tags, caching and sign wording ([6ac9590](https://github.com/davidski/quicken-exporter/commit/6ac9590188878552fc071a2f765411c8c86e7b87))
* **skill:** cover investment cash flows and performance ([#9](https://github.com/davidski/quicken-exporter/issues/9)) ([525c4eb](https://github.com/davidski/quicken-exporter/commit/525c4eb10bafb47857e9c30ac8a189d600289ded))
* **skill:** exclude budget parent rollup rows when summing ([#14](https://github.com/davidski/quicken-exporter/issues/14)) ([e05b6df](https://github.com/davidski/quicken-exporter/commit/e05b6df0a66c945a80b1dbf2159d11c75595e6be))
* **skill:** query categories and transfers by id ([fc3650f](https://github.com/davidski/quicken-exporter/commit/fc3650f2e9c6d931dad8c0a00575850c778b7f34))
* **skill:** refresh quicken-sqlite-query for tags, signs, transfers and caching ([9019c03](https://github.com/davidski/quicken-exporter/commit/9019c037eb9e4afe7e7242e3f6c29f24c366daf4))
* unpaired_transfers can hold historical residue ([9956108](https://github.com/davidski/quicken-exporter/commit/995610828e15d8b84039223de7e0c4f2f3d5aef9))


### Dependencies

* **deps:** update dependency astral-sh/uv to v0.13.10 ([e2892c3](https://github.com/davidski/quicken-exporter/commit/e2892c3ff2e6fe560fb5a3b7f92be6a477712c8f))
* **deps:** update dependency pytest to v9.2.0 ([7b8bc06](https://github.com/davidski/quicken-exporter/commit/7b8bc066c7c109a9f2366a7509c9e2cb16de23c4))


### Miscellaneous

* remove QIF input path ([1332f0b](https://github.com/davidski/quicken-exporter/commit/1332f0b38f272d91a796cd2d105a4b389c4ae403)), closes [#39](https://github.com/davidski/quicken-exporter/issues/39)
