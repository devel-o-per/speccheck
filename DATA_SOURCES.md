# Data Sources

This file lists every document used to develop and evaluate SpecCheck, with its origin, version and download date. Last updated: Dec 1, 2026 (Person B).

All documents in `data/specs/`, `data/submittals/`, `data/bids/` and `data/heldout/` are public documents, downloaded from the publisher's, owner's or manufacturer's website, except the synthetic files listed in Section 7, which are marked as synthetic in their file names and on every page. No values, model numbers or vendors outside these documents are used in tests or outputs.

The "Text extraction" column records the result of a manual copy-paste check. Notes describe layout issues relevant to PDF parsing and citation matching.

## 1. Specifications (`data/specs/`)

| File | Equipment | Region | Publisher | Title / identifier | Version / date | Source URL | Retrieved | Text extraction | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| spec_generator_us_vre.pdf | Generator | US, 60 Hz | Virginia Railway Express | Section 26 32 13.13, Diesel-Engine-Driven Generator Set | 05/07/2026 | https://www.vre.org/assets/1/6/Attachment_5_-_VRE_SPEC_FOR_DIESEL-ENGINE-DRIVEN_GENERATOR_SETS.pdf | 2026-11-24 | Clean | 60 kW trailer-mounted unit. Page footers are interleaved with body text on extraction. One unresolved bracketed option. |
| spec_transformer_us_snopud.pdf | Transformer | US, 60 Hz | Snohomish County PUD | Material Standard B-636318.1, 3Ø Padmounted Transformers, Rev. 20 | Aug 17, 2020 | https://esr.snopud.com/Content/Material/PDF/B%20-%20636318.1%203ph%20Padmounted%20Transformers.pdf | 2026-11-24 | Clean, some missing spaces | Some words extract without spaces. Several items refer to a Special Provision Sheet that is not part of the document. |
| spec_switchgear_in_iitk.pdf | Switchgear, transformer | India, 50 Hz | IIT Kanpur, Institute Works Department | NIT No. 01/EE/Elect/2025-26, new 11/0.433 kV substation with 2x2500 kVA transformers for NSM data centre extension | April 2025 | https://iitk.ac.in/iwd/file/2025/01-EE-Elect-2025-26/Contractdocument01.pdf | 2026-11-24 | Clean | 130 pages. Two-column tables separate labels from values on extraction. Line-end hyphenation splits words. |
| spec_generator_in_aiims.pdf | Generator | India, 50 Hz | AIIMS Rishikesh | NIT 47/01/S.I.T.C DG SETS/2019/RIS/ES-437, 2250 kVA DG set | 03-02-2020 | https://aiimsrishikesh.edu.in/tenders/nit%20with%20boq.pdf | 2026-11-24 | Clean | Quantity is stated as both "1 x 2250 KVA" and "2 x 2250 KVA" in different places. Technical requirements follow the commercial sections. |
| spec_transformer_us_columbus.pdf | Transformer | US, 60 Hz | City of Columbus, Division of Power | TDMIS-9072, Transformers – Pad-Mounted, Three-Phase – Conventional | rev. 11/2019 | https://www.columbus.gov/files/sharedassets/city/v/1/utilities/documents/power-tdmis/9072-transformers-pad-mounted-three-phase.pdf | 2026-11-24 | Clean | Former held-out v1; moved to dev (P11, P12) after its single run on Nov 28. |
| spec_transformer_us_auburn_225kva.pdf | Transformer | US, 60 Hz | Auburn University | Padmounted Transformer (225 kVA) specification, bid B0007882 | May 2017 | https://iss.auburn.edu/biddocs/20003/B0007882/TransformerSpec225kVA2017MAY2017.pdf | 2026-11-29 | Clean | 5 pages. Former held-out v3 (P23, P26); moved to dev after its single run on Dec 1. |
| spec_transformer_us_clarkpud.pdf | Transformer | US, 60 Hz | Clark Public Utilities | Technical Specifications, Three-Phase Padmounted Transformers | Revised 11/21 | https://www.clarkpublicutilities.com/wp-content/uploads/2019/01/2021-Nov-3Ph-Padmount-Transformer.pdf | 2026-11-29 | Clean | 12 pages. Former held-out v3 (P24, P25). |
| spec_generator_us_albany_rwps_appendix_a.pdf | Generator, transfer switch | US, 60 Hz | City of Albany, Oregon (Public Works) | WTP-22-01 AM-WTP Raw Water Pump Station Generator, Appendix A (Sections 16232 Packaged Diesel Generator, 16416 Automatic Transfer Switch) | 2023 | https://albanyoregon.gov/images/stories/finance/bids/589-WTP-22-01_AM-WTP_Raw_Water_Pump_Station_Generator/03_Appendix_A.pdf | 2026-11-30 | Clean | 72 pages; labelled pages 65-72. Former held-out v4 (P27); moved to dev after its single run on Dec 2. |
| spec_switchgear_us_austin_e1533.pdf | Switchgear | US, 60 Hz | City of Austin (Austin Energy) | Specification E-1533, IFB 1100 CPG1004 Switchgears Air Insulated | Nov 2025 | https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=143049 | 2026-11-30 | Clean | Spec for the second real-bid S2 test (former held-out v4). |
| spec_generator_us_faypwc.pdf | Generator, paralleling switchgear | US, 60 Hz | Fayetteville Public Works Commission | PWC2223021, Replace Standby Power Generator at the Cross Creek WRF, Technical Specifications (Section II) | September 2022 | https://www.faypwc.com/wp-content/uploads/2022/10/PWC2223021-Replace-Standby-Power-Generator-at-the-Cross-Creek-WRF-Technical-Specifications.pdf | 2026-11-28 | Clean | 92 pages. Former held-out v2; moved to dev (P13–P15) after its runs on Nov 28–29. Either/or requirements and one-of voltage lists. |
| spec_generator_us_scf_vnpcc.pdf | Generator | US, 60 Hz | Southcentral Foundation (KPB Architects) | ITB24-1135, Section 26 3200 Packaged Engine Generator Assemblies, Benteh Nuutah Valley Native Primary Care Center New Generator | 10-27-2023 | https://southcentralfoundation.com/wp-content/uploads/2024/09/ITB24-1135-VNPCC-26-32-00-PACKAGED-ENGINE-GENERATOR-ASSEMBLIES.pdf | 2026-11-29 | Clean | 16 pages. Kohler KD900 basis of design; substitutions allowed. Pair P16. |
| spec_generator_us_scf_vnpcc_part2.pdf | Generator | US, 60 Hz | Southcentral Foundation | Same document, pages 3–14 only (end of Part 1 and Part 2 – Products) | 10-27-2023 | cut from spec_generator_us_scf_vnpcc.pdf with qpdf | 2026-12-01 | Clean | Demo input for `scripts/run_illustrative_package.py --real-scf`. Not a separate source. |
| spec_transformer_us_austin_multitap.pdf | Transformer | US, 60 Hz | City of Austin | IFB 2200 MLJ1026REBID, Specification, Multi-tap Transformer (2500/2800 kVA) | Jan 2025 | https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=142155 (Section 0500) | 2026-11-30 | Clean | 5 pages. Delivery within 336 calendar days. Spec for the S2 real-bid test. |
| spec_synthetic_generator_ng150.pdf, spec_synthetic_generator_diesel200.pdf, spec_synthetic_generator_diesel600.pdf | Generator | – | SpecCheck team (synthetic) | One-page test specs, one requirement per line | 2026-11-30 | built by `scripts/build_realpage_pairs.py` | – | Clean | SYNTHETIC specs written against REAL submittal pages (P17–P19). Marked synthetic in the file name. |
| spec_synthetic_generator_riverside_263213.pdf | Generator | – | SpecCheck team (synthetic) | Section 26 32 13 excerpt, Riverside Pump Station (illustrative) | 2026-12-01 | built by `scripts/build_illustrative_package.py` | – | Clean | ILLUSTRATIVE demo package; see Section 7. |

| spec_generator_us_loxahatchee_sec170.pdf | Generator, transfer switch | US, 60 Hz | Loxahatchee River District (Florida) | Bid document 22-008-00118, Section 170 (original pp.128-132) | 2022 | URL to be added by Person B (public bid document BidDocument_22-008-00118.pdf) | Nov 2026 | Clean | 5 pages. BLIND dev group (former held-out v5, never run as held-out): totals only, see section 6. |
| spec_transformer_us_austin_autotransformer_e0667_add2.pdf | Transformer | US, 60 Hz | City of Austin (Austin Energy) | IFB 1100 DTB1012REBID, Section 0500 (Specification E-0667) + Addendum 2 | 2020 | https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=134291 | Dec 2026 | Clean | 68 pages. Spec for the blind S2 test (solicitation later cancelled, so no award). |

## 2. Product data sheets and submittals (`data/submittals/`)

| File | Equipment | Region | Manufacturer / submitter | Title / models | Version / date | Source URL | Retrieved | Text extraction | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ds_generator_cummins_c60d6c_60hz.pdf | Generator | 60 Hz | Cummins Power Generation | NAS-6211a-EN, QSB5 series 50–125 kW: C50D6C, C60D6C, C80D6C, C100D6C, C125D6C | 9/16 | https://www.cummins.com/sites/default/files/2024-06/NAS-6211-EN.pdf | 2026-11-24 | Clean | Model under test: C60D6C. States UL 2200 listing as "available". |
| ds_generator_cummins_c60d6r_60hz.pdf | Generator | 50/60 Hz | Cummins | S-6569 rental product specification: C44D5R, C66D5R, C40D6R, C60D6R | 06/21 | https://www.cummins.com/sites/default/files/Events/Mobile-Power-Launch/S-6569.pdf | 2026-11-24 | Clean | Model under test: C60D6R. Sheet covers 50 Hz and 60 Hz models. No UL 2200 reference. |
| ds_generator_cummins_c2250d5p_50hz.pdf | Generator | India, 50 Hz | Cummins India Limited | QSK60 2000–2250 kVA Prime: C2000 D5 P, C2250 D5 P | Revision-2, 07/2018 | https://www.cummins.com/sites/default/files/india/gen-set-specs/QSK60-2000_2250kVA.pdf | 2026-11-24 | Clean | Ratings are prime ratings. The ® symbol is displaced on extraction. |
| ds_generator_cummins_c2250d5s_50hz.pdf | Generator | India, 50 Hz | Cummins India Limited | QSK60 2250–2500 kVA Standby: C2250 D5S, C2500 D5S | Revision-01, 04-2022 (as printed) | https://www.cummins.com/sites/default/files/2023-05/2250-2500kVA-QSK60_Rev-03.pdf | 2026-11-24 | Clean | Ratings are standby ratings. URL refers to Rev-03; the printed document code is Revision-01. |
| ds_switchboard_iem_ul891.pdf | Switchboard | US, UL 891 | The New IEM LLC | Product Sheet, Low Voltage Switchboards UL 891 | 2025_01_03_Rev01 | https://www.iemfg.com/system/uploads/fae/file/asset/112/IEM-ProductSheet-LV-SwitchboardUL891-20250402-NEW.pdf | 2026-11-24 | Clean | Product family sheet; ratings are given as ranges. |
| ds_switchboard_abb_tmaxlink.pdf | Switchboard | US, UL 891 | ABB Inc. | Tmax Link, 1SXU210196L0201 | April 2014 | https://library.e.abb.com/public/33e4528a746512fe85257cd100406633/1SXU210196L0201_v4.pdf | 2026-11-24 | Clean | Describes a UL 891 switchboard design program for OEMs rather than a single assembled product. |
| ds_transformer_cws_750kva_60hz.pdf | Transformer | US, 60 Hz | CWS Engineering | CWS-750-3P-12.4-480Y, 750 kVA pad-mounted transformer | Aug-25 | https://www.coilws.com/images/CWS-750-3P-12.4-480Y.pdf | 2026-11-24 | Clean, rows merged | Table rows extract onto single lines. No impedance value given. |
| ds_transformer_eaton_padmount.pdf | Transformer | US/Canada, 60 Hz | Eaton | Pad-Mounted Transformers, Sheet 17, CA08104001E | April 2016 | https://eaton.com/content/dam/eaton/products/design-guides---consultant-audience/canada/cag/eaton-pad-mounted-transformers-consulting-application-guide-tb01909001e-tab-17-ca08104001e-ca.pdf | 2026-11-24 | Clean, columns mixed | 22-page catalog covering multiple kVA ratings. Loss values are typical, not guaranteed. |
| ds_transformer_siemens_geafol_50hz.pdf | Transformer | IEC, 50/60 Hz | Siemens AG | GEAFOL Neo / CARECO cast-resin transformers, MSDT201901 | 2019 | https://assets.new.siemens.com/siemens/assets/api/uuid:87d559ac-1ef0-4230-bff6-8ecd2897827a/gzbianyaqi.pdf | 2026-11-24 | Clean | Merged cells: frequency, secondary voltage, vector group and impedance appear once for several rows. |
| ds_transformer_prolecge_padmount.pdf | Transformer | US, 60 Hz | Prolec GE | Three-Phase Pad-Mounted Transformers | – | https://www.gevernova.com/grid-solutions/products/brochures/CommercialThreePhasePadMounted.pdf | 2026-11-24 | Clean | Former held-out v1 (P11). |
| ds_transformer_ermco_padmount.pdf | Transformer | US, 60 Hz | ERMCO | Three-Phase Pad-Mounted Distribution Transformer | Rev 6/16/26 | https://www.ermco-eci.com/wp-content/uploads/2026/06/ThreePhPadMnt-Final.pdf | 2026-11-24 | Clean | Former held-out v1 (P12). |
| ds_transformer_cooper_osu_drawings.pdf | Transformer | US, 60 Hz | Eaton (Cooper Power series), for Oklahoma State University | Three-phase pad-mounted transformer outline drawings and nameplates (models incl. 00026P09X2CA, 00026P13X1MA) | 4/25/2017 | https://fm.okstate.edu/site-files/documents/engineering-guidelines-appendices/appendix-components/appendix-f/01_osu-transformers.pdf | 2026-11-29 | Mixed: 6 of 34 pages have a text layer; the rest are drawings | Former held-out v3 (P23, P24). Some values (taps, impedance) appear only in nameplate pictures. |
| ds_transformer_vatransformer_padmount.pdf | Transformer | US, 60 Hz | Virginia-Georgia Transformer (VT-GT) | Pad Mount Transformers for Utilities flyer | 2022 | https://www.vatransformer.com/wp-content/uploads/2022/11/pad-mounts-for-utilities-flyer.pdf | 2026-11-29 | Clean | 2-page product flyer. Former held-out v3 (P25, P26). |
| ds_generator_cummins_dqca_albany_submittal.pdf | Generator, transfer switch | US, 60 Hz | Cummins Inc., for the City of Albany (Addendum #1, Feb 8 2023) | Cummins 600DQCA generator set and 2000 A transfer switch submittal package | 110 pp. | https://albanyoregon.gov/images/stories/finance/bids/589-WTP-22-01_AM-WTP_Raw_Water_Pump_Station_Generator/06_Addendum_1_WTP-22-01.pdf | 2026-11-30 | Mixed | Former held-out v4 (P27). |
| ds_generator_cummins_dfek_submittal_60hz.pdf | Generator | US, 60 Hz | Cummins Sales and Service for Central States Diesel Generators | CSDG – 500 kW, Cummins DFEK 500 submittal (bill of material, spec and data sheets, drawings) | 48 pp. | https://csdieselgenerators.com/Images/Generators/3076/Cummins-DFEK-submittal.pdf | 2026-11-28 | Clean | Former held-out v2 (P13). A real configured submittal. |
| ds_generator_cummins_s1582_60hz.pdf | Generator | US, 60 Hz | Cummins | S-1582 specification sheet, QSX15 series, DFEJ / DFEK | 08/17 | https://powersuite.cummins.com/PS5/PS5Content/SiteContent/en/Binary_Asset/pdf/Commercial/Diesel/s-1582.pdf | 2026-11-28 | Clean | Former held-out v2 (P14). Multi-model sheet; model under test DFEJ. Same document code and date as the Cummins original; our copy was re-saved by a third party (Acrobat, Jan 2025). |
| ds_generator_cat_d500gc_60hz.pdf | Generator | US, 60 Hz | Caterpillar | Cat D500 GC diesel generator set specification sheet, LEHE2011-07 | 04/21 | https://www.toromontpowersystems.com/docs/librariesprovider4/gc-contractor-serie---specs-2021/lehe2011-07_d500-gc.pdf | 2026-11-28 | Clean | Former held-out v2 (P15). |
| ds_generator_cummins_dqfac_scf_submittal.pdf | Generator | US, 60 Hz | Cummins Inc. for Southcentral Foundation | SCF ITB24-1135 Facilities New Generator, Cummins DQFAC 900 kW submittal (BOM with selected options, spec sheets, enclosure BOM with exception list) | 110 pp. | https://www.southcentralfoundation.com/wp-content/uploads/2026/05/Cummins-Submittal-SCF-ITB24-1135-Faclities-New-Generator.pdf | 2026-11-29 | Mixed: some pages have a garbled text layer | Real submittal for the same project as spec_generator_us_scf_vnpcc.pdf (P16). 8 real deviations. |
| ds_generator_cummins_c150n6_csdg_record.pdf | Generator | US, 60 Hz | Cummins for Central States Diesel Generators | Record submittal, Cummins C150N6 150 kW natural gas (bill of material July 21, 2020) | pp. 1–12 of 31 | https://csdieselgenerators.com/Images/Generators/2711/Cummins-C150N6-submittal.pdf | 2026-11-29 | Clean | P17. BOM feature codes pick the option column (B943-2). |
| ds_generator_cat_d200gc_csdg_submittal.pdf | Generator | US, 60 Hz | Caterpillar dealer (Submittal TES-001268, "C7.1 - 200kw") | Cat D200 GC submittal | pp. 1–8 of 78, dated 5/14/2026 | https://csdieselgenerators.com/Images/Generators/5077/new-caterpillar-c71-200kw-submittal-1779198143.pdf | 2026-11-29 | Mixed: picture BOM page, doubled-letter text | P18. "NO 2ND CIRCUIT BREAKER" line; 200 vs 400 kW conflict. |
| ds_generator_kohler_600reozvb_ellington_submittal.pdf | Generator | US, 60 Hz | J.E. Shea / Kohler, for Windermere Elementary School, Ellington, CT (State Project No. 048-0060) | Kohler 600REOZVB generator submittal with engineer's review markups | pp. 1–12 of 133, dated 07/14/23 | https://resources.finalsite.net/images/v1698333885/ellingtonctgov/k1vjfh7cox1tyal9yom9/WES_26_28_26_-_26_32_13__Submittal_7-18-23_-_CES_Review.pdf (Town of Ellington) | 2026-11-29 | Clean; reviewer markups are in the PDF comment layer | P19. Markups are never cited. |
| ds_generator_synthetic_riverside_vendor{a,b,c}.pdf | Generator | – | SpecCheck team (synthetic) | Configured submittals of fictional Vendors A–C (models X-200D, Y-200, Z-200C) | 2026-12-01 | built by `scripts/build_illustrative_package.py` | – | Clean | ILLUSTRATIVE; see Section 7. |

| ds_generator_generac_sd080_loxahatchee_ls160.pdf | Generator, transfer switch | US, 60 Hz | Genset Services (Generac), owner-furnished equipment proposal | Appendix D of bid document 22-008-00118 (original pp.167-180) | 2022 | URL to be added by Person B (same bid document) | Nov 2026 | Clean | BLIND dev group (former held-out v5, never run as held-out): totals only, see section 6. |
| ds_generator_generac_sd060_loxahatchee_ls296.pdf | Generator, transfer switch | US, 60 Hz | Genset Services (Generac), owner-furnished equipment proposal | Appendix E of bid document 22-008-00118 (original pp.182-195) | 2022 | URL to be added by Person B (same bid document) | Nov 2026 | Clean | BLIND dev group (former held-out v5, never run as held-out): totals only, see section 6. |

## 3. Real bids (`data/bids/austin_multitap/`, `data/bids/austin_switchgear/`, `data/bids/austin_autotransformer/`)

| Files | Purchase | Publisher | Source URL | Retrieved | Notes |
| --- | --- | --- | --- | --- | --- |
| bid_pulsemac.xlsx, bid_mva_power.xlsx, bid_akl_engineering.xlsx, bid_bell_electrical.xlsx, bid_alamo_transformer.xlsx, bid_twenty_percent_plus.pdf, bid_kbs_electrical.pdf | IFB 2200 MLJ1026REBID, 2500/2800 kVA multi-tap transformer | City of Austin (vendor price offer documents, public record) | https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=142155 | 2026-11-30 | 7 real bids: 5 Excel sheets, 1 text PDF, 1 rotated scan. Delivery written in days or weeks. Award by points to PulseMAC Solutions (bid tab, March 7, 2025). Answer key: `eval/s2_real_keys/austin_multitap.json`. |
| bid_kbs.xlsx, bid_power_equip.xlsx, bid_priester_mell.xlsx, bid_techline.xlsx (`data/bids/austin_switchgear/`) | IFB 1100 CPG1004, Switchgears Air Insulated (8 line items) | City of Austin (Austin Energy) | https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=143049 | 2026-11-30 | 4 real Excel bids: NO BID lines, lead times per line in mixed units, a lead time counted from drawings, freight added to the invoice. Award to Priester-Mell & Nicholson (only bid pricing all 8 items). Answer key: `eval/s2_real_keys/austin_switchgear.json`. Former held-out v4 S2 test. |

| 9 files in `data/bids/austin_autotransformer/` (original file names kept) | IFB 1100 DTB1012REBID, 345-138 kV auto-transformer | City of Austin (Austin Energy; vendor price offer documents, public record) | https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=134291 | Dec 2026 | BLIND S2 test (former held-out v5): Excel, a zip, upright and rotated scans. Solicitation cancelled, so reading checks only. Answer key: `eval/s2_real_keys/austin_autotransformer.json` (`"blind": true`, the scorer prints totals only). |

## 4. Held-out evaluation sets (private until used)

Four held-out rounds are prepared and stored privately by Person B, outside this repository. They contain only real public documents: specs paired with the real submittal from the same project, and real vendor bid files from real public purchases. Each round is run once with `scripts/run_heldout.py` (AI cache off) and is never used for development before its run.

The sources of each held-out round are added to this file **after** that round has been run, so they cannot influence development. A round that misses the target moves into dev (as happened to v1 → P11–P12, v2 → P13–P15, v3 → P23–P26 and v4 → P27 plus the Austin switchgear bids). v5 was not run: on Dec 3 it became the BLIND dev group (P28–P29 and the Austin auto-transformer bids), a validation set whose rows are never shown, because it shares its spec with the v7 progress-check set. v6 was run once on 2026-12-08 as the final, published round (tag `s1-r3c`; results in the README). Its sources: City of Tampa, Lantana stormwater pump station (contract 27-C-00004, Section 16216 Engine Generator, with the reviewed Caterpillar D40GC submittal); City of Winnipeg, Burrows Avenue pumping station (bid opportunity 803-2016, Sections 26 32 10 and 26 36 23, with the Kohler 45REZG shop drawings); and City of Austin IFB 1100 DTB1020 (3-phase pad-mounted transformers, 9 vendor bid files, https://financeonline.austintexas.gov/afo/account_services/solicitation/solicitation_details.cfm?sid=134687). These files stay in the private folder.

## 5. Evaluation pairs

Each S1 case compares one specification with one data sheet or submittal. The full case list, with expected results, is in `eval/dev_labels.csv`.

| ID | Specification | Data sheet / submittal | Purpose |
| --- | --- | --- | --- |
| P01 | spec_generator_us_vre.pdf | ds_generator_cummins_c60d6c_60hz.pdf | Matching product; qualified listing wording |
| P02 | spec_generator_us_vre.pdf | ds_generator_cummins_c60d6r_60hz.pdf | Model not on the acceptable list; missing certification; multi-model sheet |
| P03 | spec_generator_in_aiims.pdf | ds_generator_cummins_c2250d5p_50hz.pdf | Prime rating as required; quantity stated two ways; site derating not stated |
| P04 | spec_generator_in_aiims.pdf | ds_generator_cummins_c2250d5s_50hz.pdf | Standby rating offered against a prime requirement |
| P05 | spec_switchgear_in_iitk.pdf | ds_switchboard_iem_ul891.pdf | US product against Indian 415 V / 50 Hz requirement |
| P06 | spec_switchgear_in_iitk.pdf | ds_switchboard_abb_tmaxlink.pdf | Incomplete product information |
| P07 | spec_transformer_us_snopud.pdf | ds_transformer_cws_750kva_60hz.pdf | Primary connection mismatch; missing sound level |
| P08 | spec_transformer_us_snopud.pdf | ds_transformer_eaton_padmount.pdf | Selecting the correct rating from a catalog |
| P09 | spec_switchgear_in_iitk.pdf | ds_transformer_siemens_geafol_50hz.pdf | Dry-type product against an oil-immersed requirement; merged-cell values |
| P10 | spec_switchgear_in_iitk.pdf | ds_transformer_cws_750kva_60hz.pdf | 60 Hz product against 50 Hz requirement; voltage and rating mismatch |
| P11 | spec_transformer_us_columbus.pdf | ds_transformer_prolecge_padmount.pdf | Former held-out v1 |
| P12 | spec_transformer_us_columbus.pdf | ds_transformer_ermco_padmount.pdf | Former held-out v1 |
| P13 | spec_generator_us_faypwc.pdf | ds_generator_cummins_dfek_submittal_60hz.pdf | Former held-out v2; real configured submittal |
| P14 | spec_generator_us_faypwc.pdf | ds_generator_cummins_s1582_60hz.pdf | Former held-out v2; multi-model sheet |
| P15 | spec_generator_us_faypwc.pdf | ds_generator_cat_d500gc_60hz.pdf | Former held-out v2 |
| P16 | spec_generator_us_scf_vnpcc.pdf | ds_generator_cummins_dqfac_scf_submittal.pdf | Real spec vs real 110-page submittal of the same project; vendor exception list; basis of design with substitutions |
| P17 | spec_synthetic_generator_ng150.pdf | ds_generator_cummins_c150n6_csdg_record.pdf | Synthetic spec vs real pages: BOM option column, footnote condition, 80%-rated breaker, referenced section |
| P18 | spec_synthetic_generator_diesel200.pdf | ds_generator_cat_d200gc_csdg_submittal.pdf | Synthetic spec vs real pages: picture BOM page, "NO ..." line, rating conflict, doubled-letter text |
| P19 | spec_synthetic_generator_diesel600.pdf | ds_generator_kohler_600reozvb_ellington_submittal.pdf | Synthetic spec vs real pages: numbers inside long lists, warranties per referenced sections |
| P23 | spec_transformer_us_auburn_225kva.pdf | ds_transformer_cooper_osu_drawings.pdf | Former held-out v3: real drawing package, most pages are pictures; values only in nameplate pictures |
| P24 | spec_transformer_us_clarkpud.pdf | ds_transformer_cooper_osu_drawings.pdf | Former held-out v3: utility spec vs the same drawing package (other model) |
| P25 | spec_transformer_us_clarkpud.pdf | ds_transformer_vatransformer_padmount.pdf | Former held-out v3: utility spec vs a short marketing flyer (many items not stated) |
| P26 | spec_transformer_us_auburn_225kva.pdf | ds_transformer_vatransformer_padmount.pdf | Former held-out v3: Auburn spec vs the same flyer |
| P27 | spec_generator_us_albany_rwps_appendix_a.pdf | ds_generator_cummins_dqca_albany_submittal.pdf | Former held-out v4: owner-furnished generator and ATS; the spec asks mostly for listings, standards and features |
| P28 | spec_generator_us_loxahatchee_sec170.pdf | ds_generator_generac_sd080_loxahatchee_ls160.pdf | BLIND group (former held-out v5) |
| P29 | spec_generator_us_loxahatchee_sec170.pdf | ds_generator_generac_sd060_loxahatchee_ls296.pdf | BLIND group (former held-out v5) |
| P20–P22 | spec_synthetic_generator_riverside_263213.pdf | ds_generator_synthetic_riverside_vendor{a,b,c}.pdf | ILLUSTRATIVE (fully synthetic); `eval/illustrative_labels.csv`, not part of the dev score |

## 6. Test labels (`eval/`)

| File | Pairs | Rows | complies | deviates | missing | needs_review | Trap cases |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `dev_labels.csv` | P01–P19, P23–P27 | 301 | 158 | 36 | 41 | 66 | 57 |
| `illustrative_labels.csv` | P20–P22 (synthetic) | 69 | 57 | 7 | 2 | 3 | 7 |
| `blind_labels.csv` | P28–P29 (BLIND, former held-out v5) | 64 | 33 | 4 | 12 | 15 | 9 |
| held-out rounds | private | v6: 47 rows (the final run); v7: 33 rows (repeatable progress check, never published) | published after each run | | | | |

`blind_labels.csv` is scored with the same `eval/score.py`. Because its name starts with `blind_`, the scorer prints only totals (accuracy, accuracy on answered rows, review rate, real deviations marked complies, false alarms) and writes no details file. Its rows are not looked at during development.

Every label row also has an edge-case tag (`eval/dev_tags.csv`, vocabulary in `eval/edge_case_tags.csv`), so scores are reported per edge case.

Method:

- Each row records the requirement and the product statement as exact quotes with page numbers. Page numbers are PDF page positions (first page = 1), not the numbers printed in page footers.
- Rows were drafted with AI assistance and then checked. Every quote is matched automatically against the text of its stated page (pdfplumber and pdftotext, raw and layout modes). Picture pages and merged-cell tables were checked against the rendered page image. About 30 development rows were also reviewed by a team member against the PDF.
- Labels are written from the documents only, never from SpecCheck output. A label changes only with a written reason in its build script or `eval/SCORER_NOTES.md`.
- A requirement the document does not address is `missing`. A feature listed only as "available" or "optional" is not standard equipment. A key detail not stated, a condition or footnote, a conflict inside the documents, or an equivalence that needs an engineer is `needs_review`.
- Trap cases are situations where a confident answer would be wrong, such as qualified listing wording, a quantity stated two ways, a standby rating offered against a prime requirement, values in merged table cells, or an option shown in a catalog but not selected in the bill of material.
- `submitted_model` names the model under test when a sheet covers several models. It is blank for catalogs and product-family sheets.

## 7. Synthetic data

Synthetic files have "synthetic" in the file name and a footer on every page. Vendors, products and the Riverside project are fictional. Synthetic data is used for demos and for finding bugs, **never for an accuracy number**.

| File | Type | Based on | Created | Notes |
| --- | --- | --- | --- | --- |
| data/bids/bid_vregen_vendor{a,b,c,d}_synthetic.pdf | Bids | spec_generator_us_vre.pdf and the two Cummins sheets | Nov 26 / Nov 29 | `scripts/make_synthetic_bids.py`; answer key `eval/s2s3_keys/vregen_4bids.json`. Traps: total mismatch, "ARO", fine-print freight, unpriced gap, false "fully comply". |
| data/schedules/schedule_vregen_synthetic.csv, submittal_log_vregen_synthetic.csv | Schedule, submittal log | VRE package | Nov 27 | Need-by date 25 weeks after the planned PO. |
| data/specs/spec_synthetic_generator_{ng150,diesel200,diesel600}.pdf | Test specs | Real submittal pages of P17–P19 | Nov 30 | `scripts/build_realpage_pairs.py`. |
| Riverside illustrative package: spec, 3 submittals, 3 bids, schedule and submittal log | Full package | Patterns from real public submittals and bids (configured BOMs, exception lists, "NO ..." lines, option-only items, warranty start dates, escalation clauses) | Dec 1 | `scripts/build_illustrative_package.py`; answer sheets `eval/illustrative_labels.csv` and `eval/illustrative_s2_key.json`; run with `scripts/run_illustrative_package.py`. Used for the Ripple Check demo. |

## 8. Usage

## Rights and redistribution

All documents in `data/` are publicly available: specifications, bid files and submittals from public agencies' procurement pages, and manufacturer data sheets from the manufacturers' own websites (the source of each file is listed above). They are included unchanged, without charge, only so that SpecCheck's results can be reproduced and checked. If you hold the rights to a file and want it removed, open an issue and we will replace it with a link.

The documents are used only to test SpecCheck for the Kaya AI Grand Challenge. Each finding produced by SpecCheck cites the source file, page number and an exact quote. Copyright remains with the original publishers and owners.
