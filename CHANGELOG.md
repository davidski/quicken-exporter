# Changelog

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
* **qdb:** add category_status to budget_analytics ([f999c31](https://github.com/davidski/quicken-exporter/commit/f999c31805c9015a47b63bb68765313b27e01b9a))
* **qdb:** add category_status to budget_analytics ([b3392a1](https://github.com/davidski/quicken-exporter/commit/b3392a15477d833ce949566a83cfb0483ce652e4)), closes [#27](https://github.com/davidski/quicken-exporter/issues/27)
* **schema:** add integer *_cents generated columns for money ([ff09ee1](https://github.com/davidski/quicken-exporter/commit/ff09ee118ac7ee063806863d461bafb40f0f80b7))
* **schema:** bump schema version to 41 (42 with saved reports) ([e5dd0d2](https://github.com/davidski/quicken-exporter/commit/e5dd0d2126e77427831e6afe909f45c4e15d8e72))
* **schema:** P1 schema fixes (fixed scale, cents, as-of, unique ref) ([e1ecadc](https://github.com/davidski/quicken-exporter/commit/e1ecadc7ad12c9aa58cd87375cb0e4f58570df19))
* **skill:** add agent metadata and cache helper test ([efd6b40](https://github.com/davidski/quicken-exporter/commit/efd6b40ae2c07e1cf866da9bd99740ab55568a7f))
* **sqlite:** link transfer split lines to their other leg ([039338e](https://github.com/davidski/quicken-exporter/commit/039338e54ebe21374c4d55fbd25b2539f5afe5d1))
* **sqlite:** link transfer split lines to their other leg ([71e2a28](https://github.com/davidski/quicken-exporter/commit/71e2a28eab04548294b1374af5e768d5711c5ca7)), closes [#34](https://github.com/davidski/quicken-exporter/issues/34)
* **windows:** install the export bundle from a GitHub release ([fdcbf2e](https://github.com/davidski/quicken-exporter/commit/fdcbf2eced33ba805fedb79ecc94665d41e34e93))


### Bug Fixes

* **budgets:** attribute group-sentinel budget lines to parent categories ([d15e7c0](https://github.com/davidski/quicken-exporter/commit/d15e7c0ac8ef5e5ee79a06231b58d07674957313))
* **budgets:** attribute group-sentinel budget lines to their parent category ([cf6e4f0](https://github.com/davidski/quicken-exporter/commit/cf6e4f0c729f87fc38806112e3cf0e67e9a68f03))
* **export:** keep full precision for StkSplit ratios; note cents columns need schema 41 ([9fbeda9](https://github.com/davidski/quicken-exporter/commit/9fbeda9efb15ad19245aa51c4d7c01c48b200eee))
* **export:** remove internal accounts' rows with the accounts ([8f9f9bc](https://github.com/davidski/quicken-exporter/commit/8f9f9bc91be03d0d00500a0fdda67bbb81b17855))
* **export:** stop exporting the --Split-- marker as a category ([91f18b1](https://github.com/davidski/quicken-exporter/commit/91f18b13c7c122070f9089fa548b5329b4fb492e))
* **export:** write money, shares and prices at a fixed decimal scale ([05c7362](https://github.com/davidski/quicken-exporter/commit/05c7362666bf01acea6e6df8b3bdd03b9d29afbe))
* **extractor:** write full security names to qdb-securities.tsv ([50442cb](https://github.com/davidski/quicken-exporter/commit/50442cb7d53969441add73e4250e22b7d45cf748))
* name skills group after author ([0b41a8f](https://github.com/davidski/quicken-exporter/commit/0b41a8f28448100ffc67c4fc586b8b3b853ce5c7))
* **password:** allow qdb.dll 27.1.68.31 or newer via builder signature scan ([#13](https://github.com/davidski/quicken-exporter/issues/13)) ([ea77b6c](https://github.com/davidski/quicken-exporter/commit/ea77b6c2fc30f86175e7c461689ca98422d0a898)), closes [#11](https://github.com/davidski/quicken-exporter/issues/11)
* **qdb:** bump schema to 38 and tighten budget status tests per review ([49c0fb9](https://github.com/davidski/quicken-exporter/commit/49c0fb9b7b8d58a6dc4854855ff1f1ebff90378f))
* **qdb:** export Bought, SoldX and Removed amounts as negative ([a765b80](https://github.com/davidski/quicken-exporter/commit/a765b80fca275e0a9a31364b3f3f820bdb80477d))
* **qdb:** export Bought, SoldX and Removed amounts as negative ([214e1d3](https://github.com/davidski/quicken-exporter/commit/214e1d3d8c0486acbe85b5e35db477a1a921bdc6)), closes [#32](https://github.com/davidski/quicken-exporter/issues/32)
* **qdb:** export investment commission ([0ccc369](https://github.com/davidski/quicken-exporter/commit/0ccc369c8e1cc7f5ec0f691e77c163396e638b00))
* **qdb:** export investment commission from register offset 0xAB ([210127a](https://github.com/davidski/quicken-exporter/commit/210127af3747a43b907223d422c7d1948e49a891)), closes [#22](https://github.com/davidski/quicken-exporter/issues/22)
* **qdb:** export register and split tag assignments ([95e3227](https://github.com/davidski/quicken-exporter/commit/95e32272d6aa9413cc0c6365da8741a7deab291e))
* **qdb:** export register and split tag assignments ([4a11829](https://github.com/davidski/quicken-exporter/commit/4a118290b196718bfadd442b3e39f75cf2b96eb2)), closes [#17](https://github.com/davidski/quicken-exporter/issues/17)
* **qdb:** name investment transfers from the other account's leg ([94fb079](https://github.com/davidski/quicken-exporter/commit/94fb079f19949a010589d524a00529e874a17404))
* **qdb:** name investment transfers from the other account's leg ([8fa0442](https://github.com/davidski/quicken-exporter/commit/8fa04425e69951602518a12745d3fee1a571559e)), closes [#23](https://github.com/davidski/quicken-exporter/issues/23)
* **qdb:** read a split's second reference as a transfer only when it is an account ([63bd439](https://github.com/davidski/quicken-exporter/commit/63bd4399af52c624e05398ef2f3c8df29df5a358))
* **qdb:** read register number codes from the 0xf7 body ([e73fe22](https://github.com/davidski/quicken-exporter/commit/e73fe2206ba36ee0422cc4170242e434110cd63c))
* **qdb:** read register number codes from the 0xf7 body ([daa55c0](https://github.com/davidski/quicken-exporter/commit/daa55c0aba44baec7f0ca2a50effe36751b8e79d)), closes [#21](https://github.com/davidski/quicken-exporter/issues/21)
* **qdb:** recount investment metadata after internal-account exclusion ([c95ca4c](https://github.com/davidski/quicken-exporter/commit/c95ca4c13b222654037516ca5567d2c0a4da64c0))
* **qdb:** recount investment metadata after internal-account exclusion ([dcbf087](https://github.com/davidski/quicken-exporter/commit/dcbf087ab876dcb222dec8044c918e2f22689d70)), closes [#20](https://github.com/davidski/quicken-exporter/issues/20)
* **qdb:** recover full security names from type 0xf2 ([9618cca](https://github.com/davidski/quicken-exporter/commit/9618cca8bf4ce33eb5080e6c3ada001970bb8d6b))
* **qdb:** recover full security names from type 0xf2 ([ee6f62e](https://github.com/davidski/quicken-exporter/commit/ee6f62e21b78725d30fb7dee636bd8f615bda0cc))
* **qhi:** read records at the start of each 1024-byte page ([#10](https://github.com/davidski/quicken-exporter/issues/10)) ([22aa669](https://github.com/davidski/quicken-exporter/commit/22aa66922ea678b9412315b2fb070e2e24100f1d))
* **qph:** walk price-history series list and keep whole-number prices ([75b16b9](https://github.com/davidski/quicken-exporter/commit/75b16b955f98abb08a45619608669d04fd68998c))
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
* drop private project name from decoder comments ([e186c1c](https://github.com/davidski/quicken-exporter/commit/e186c1c14a28fe7a29f36ac51e9f7dcb16314d2d))
* drop private project name from decoder comments ([d0a139c](https://github.com/davidski/quicken-exporter/commit/d0a139c8b3abba80f3962777d441b82e263da6b1))
* **readme:** install all bundled skills ([9ad94a7](https://github.com/davidski/quicken-exporter/commit/9ad94a7e8357c313da67ca7caf7ff6ea3c5825d6))
* **readme:** install all bundled skills ([0127959](https://github.com/davidski/quicken-exporter/commit/012795939a1bc299b65c0bb5d3d5e56b2182f560))
* **schema:** exclude split transfer legs from spending example ([82a8dad](https://github.com/davidski/quicken-exporter/commit/82a8daded6a56be0426535fb530d21993d9e6c32))
* **schema:** state banking balance periods cover Bank/Banking/Cash only ([79acc20](https://github.com/davidski/quicken-exporter/commit/79acc20c244c1e9ad00724ce8a7250d5652cb0da))
* Simplify the README, removing some sloppy text ([9fd09f4](https://github.com/davidski/quicken-exporter/commit/9fd09f4f96f10fcd8c52c47db35083f1ce635fec))
* **skill:** address review on tags, caching and sign wording ([6ac9590](https://github.com/davidski/quicken-exporter/commit/6ac9590188878552fc071a2f765411c8c86e7b87))
* **skill:** cover investment cash flows and performance ([#9](https://github.com/davidski/quicken-exporter/issues/9)) ([525c4eb](https://github.com/davidski/quicken-exporter/commit/525c4eb10bafb47857e9c30ac8a189d600289ded))
* **skill:** exclude budget parent rollup rows when summing ([#14](https://github.com/davidski/quicken-exporter/issues/14)) ([e05b6df](https://github.com/davidski/quicken-exporter/commit/e05b6df0a66c945a80b1dbf2159d11c75595e6be))
* **skill:** query categories and transfers by id ([fc3650f](https://github.com/davidski/quicken-exporter/commit/fc3650f2e9c6d931dad8c0a00575850c778b7f34))
* **skill:** refresh quicken-sqlite-query for tags, signs, transfers and caching ([a30f635](https://github.com/davidski/quicken-exporter/commit/a30f635d1edd577e11d5ea93a2977035a57c2fff))
* **skill:** refresh quicken-sqlite-query for tags, signs, transfers and caching ([9019c03](https://github.com/davidski/quicken-exporter/commit/9019c037eb9e4afe7e7242e3f6c29f24c366daf4))
* unpaired_transfers can hold historical residue ([9956108](https://github.com/davidski/quicken-exporter/commit/995610828e15d8b84039223de7e0c4f2f3d5aef9))


### Dependencies

* **deps:** update dependency astral-sh/uv to v0.13.10 ([2c9a300](https://github.com/davidski/quicken-exporter/commit/2c9a300a30a90b2208f2dfc8920e6c8ea6d623b5))
* **deps:** update dependency astral-sh/uv to v0.13.10 ([e2892c3](https://github.com/davidski/quicken-exporter/commit/e2892c3ff2e6fe560fb5a3b7f92be6a477712c8f))
* **deps:** update dependency astral-sh/uv to v0.13.10 ([#43](https://github.com/davidski/quicken-exporter/issues/43)) ([2c9a300](https://github.com/davidski/quicken-exporter/commit/2c9a300a30a90b2208f2dfc8920e6c8ea6d623b5))
* **deps:** update dependency pytest to v9.2.0 ([ab02064](https://github.com/davidski/quicken-exporter/commit/ab020649c7f62f9042552b0ced9db6c829216f80))
* **deps:** update dependency pytest to v9.2.0 ([7b8bc06](https://github.com/davidski/quicken-exporter/commit/7b8bc066c7c109a9f2366a7509c9e2cb16de23c4))


### Miscellaneous

* remove QIF input path ([1332f0b](https://github.com/davidski/quicken-exporter/commit/1332f0b38f272d91a796cd2d105a4b389c4ae403)), closes [#39](https://github.com/davidski/quicken-exporter/issues/39)
