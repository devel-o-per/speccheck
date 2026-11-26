# Data Sources

This file lists every document used to develop and evaluate SpecCheck, with its origin, version and download date.

All documents in `data/specs/`, `data/submittals/` and `data/heldout/` are public documents, downloaded from the publisher's or manufacturer's website. No values, model numbers or vendors outside these documents are used in tests or outputs. Synthetic documents (bids, schedules, submittal logs) are listed separately in Section 6.

The "Text extraction" column records the result of a manual copy-paste check. Notes describe layout issues relevant to PDF parsing and citation matching.

## 1. Specifications (`data/specs/`)

| File | Equipment | Region | Publisher | Title / identifier | Version / date | Source URL | Retrieved | Text extraction | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| spec_generator_us_vre.pdf | Generator | US, 60 Hz | Virginia Railway Express | Section 26 32 13.13, Diesel-Engine-Driven Generator Set | 05/07/2026 | https://www.vre.org/assets/1/6/Attachment_5_-_VRE_SPEC_FOR_DIESEL-ENGINE-DRIVEN_GENERATOR_SETS.pdf | 2026-11-24 | Clean | 60 kW trailer-mounted unit. Page footers are interleaved with body text on extraction. One unresolved bracketed option. |
| spec_transformer_us_snopud.pdf | Transformer | US, 60 Hz | Snohomish County PUD | Material Standard B-636318.1, 3Ø Padmounted Transformers, Rev. 20 | Aug 17, 2020 | https://esr.snopud.com/Content/Material/PDF/B%20-%20636318.1%203ph%20Padmounted%20Transformers.pdf | 2026-11-24 | Clean, some missing spaces | Some words extract without spaces. Several items refer to a Special Provision Sheet that is not part of the document. |
| spec_switchgear_in_iitk.pdf | Switchgear, transformer | India, 50 Hz | IIT Kanpur, Institute Works Department | NIT No. 01/EE/Elect/2025-26, new 11/0.433 kV substation with 2x2500 kVA transformers for NSM data centre extension | April 2025 | https://iitk.ac.in/iwd/file/2025/01-EE-Elect-2025-26/Contractdocument01.pdf | 2026-11-24 | Clean | 130 pages. Two-column tables separate labels from values on extraction. Line-end hyphenation splits words. |
| spec_generator_in_aiims.pdf | Generator | India, 50 Hz | AIIMS Rishikesh | NIT 47/01/S.I.T.C DG SETS/2019/RIS/ES-437, 2250 kVA DG set | 03-02-2020 | https://aiimsrishikesh.edu.in/tenders/nit%20with%20boq.pdf | 2026-11-24 | Clean | Quantity is stated as both "1 x 2250 KVA" and "2 x 2250 KVA" in different places. Technical requirements follow the commercial sections. |

## 2. Product data sheets (`data/submittals/`)

| File | Equipment | Region | Manufacturer | Title / models | Version / date | Source URL | Retrieved | Text extraction | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ds_generator_cummins_c60d6c_60hz.pdf | Generator | 60 Hz | Cummins Power Generation | NAS-6211a-EN, QSB5 series 50–125 kW: C50D6C, C60D6C, C80D6C, C100D6C, C125D6C | 9/16 | https://www.cummins.com/sites/default/files/2024-06/NAS-6211-EN.pdf | 2026-11-24 | Clean | Model under test: C60D6C. States UL 2200 listing as "available". |
| ds_generator_cummins_c60d6r_60hz.pdf | Generator | 50/60 Hz | Cummins | S-6569 rental product specification: C44D5R, C66D5R, C40D6R, C60D6R | 06/21 | https://www.cummins.com/sites/default/files/Events/Mobile-Power-Launch/S-6569.pdf | 2026-11-24 | Clean | Model under test: C60D6R. Sheet covers 50 Hz and 60 Hz models. No UL 2200 reference. |
| ds_generator_cummins_c2250d5p_50hz.pdf | Generator | India, 50 Hz | Cummins India Limited | QSK60 2000–2250 kVA Prime: C2000 D5 P, C2250 D5 P | Revision-2, 07/2018 | https://www.cummins.com/sites/default/files/india/gen-set-specs/QSK60-2000_2250kVA.pdf | 2026-11-24 | Clean | Ratings are prime ratings. The ® symbol is displaced on extraction. |
| ds_generator_cummins_c2250d5s_50hz.pdf | Generator | India, 50 Hz | Cummins India Limited | QSK60 2250–2500 kVA Standby: C2250 D5S, C2500 D5S | Revision-01, 04-2022 (as printed) | https://www.cummins.com/sites/default/files/2023-05/2250-2500kVA-QSK60_Rev-03.pdf | 2026-11-24 | Clean | Ratings are standby ratings. URL refers to Rev-03; the printed document code is Revision-01. The ® symbol is displaced on extraction. |
| ds_switchboard_iem_ul891.pdf | Switchboard | US, UL 891 | The New IEM LLC | Product Sheet, Low Voltage Switchboards UL 891 | 2025_01_03_Rev01 | https://www.iemfg.com/system/uploads/fae/file/asset/112/IEM-ProductSheet-LV-SwitchboardUL891-20250402-NEW.pdf | 2026-11-24 | Clean | Product family sheet; ratings are given as ranges. |
| ds_switchboard_abb_tmaxlink.pdf | Switchboard | US, UL 891 | ABB Inc. | Tmax Link, 1SXU210196L0201 | April 2014 | https://library.e.abb.com/public/33e4528a746512fe85257cd100406633/1SXU210196L0201_v4.pdf | 2026-11-24 | Clean | Describes a UL 891 switchboard design program for OEMs rather than a single assembled product. |
| ds_transformer_cws_750kva_60hz.pdf | Transformer | US, 60 Hz | CWS Engineering | CWS-750-3P-12.4-480Y, 750 kVA pad-mounted transformer | Aug-25 | https://www.coilws.com/images/CWS-750-3P-12.4-480Y.pdf | 2026-11-24 | Clean, rows merged | Table rows extract onto single lines. No impedance value given. Source contains the spelling "Drian Valve". |
| ds_transformer_eaton_padmount.pdf | Transformer | US/Canada, 60 Hz | Eaton | Pad-Mounted Transformers, Sheet 17, CA08104001E | April 2016 | https://eaton.com/content/dam/eaton/products/design-guides---consultant-audience/canada/cag/eaton-pad-mounted-transformers-consulting-application-guide-tb01909001e-tab-17-ca08104001e-ca.pdf | 2026-11-24 | Clean, columns mixed | 22-page catalog covering multiple kVA ratings. Loss values are typical, not guaranteed. |
| ds_transformer_siemens_geafol_50hz.pdf | Transformer | IEC, 50/60 Hz | Siemens AG | GEAFOL Neo / CARECO cast-resin transformers, MSDT201901 | 2019 | https://assets.new.siemens.com/siemens/assets/api/uuid:87d559ac-1ef0-4230-bff6-8ecd2897827a/gzbianyaqi.pdf | 2026-11-24 | Clean | Rating table uses merged cells: frequency, secondary voltage, vector group and impedance appear once for several rows. |

## 3. Held-out evaluation set (`data/heldout/`)

These documents are reserved for the final held-out evaluation. They were opened only to prepare the held-out labels and are not used to develop or tune SpecCheck.

| File | Type | Equipment | Publisher / manufacturer | Title | Source URL | Retrieved |
| --- | --- | --- | --- | --- | --- | --- |
| spec_transformer_us_columbus.pdf | Specification | Transformer | City of Columbus, Division of Power | TDMIS-9072, Transformers – Pad-Mounted, Three-Phase – Conventional (rev. 11/2019) | https://www.columbus.gov/files/sharedassets/city/v/1/utilities/documents/power-tdmis/9072-transformers-pad-mounted-three-phase.pdf | 2026-11-24 |
| ds_transformer_prolecge_padmount.pdf | Data sheet | Transformer | Prolec GE | Three-Phase Pad-Mounted Transformers | https://www.gevernova.com/grid-solutions/products/brochures/CommercialThreePhasePadMounted.pdf | 2026-11-24 |
| ds_transformer_ermco_padmount.pdf | Data sheet | Transformer | ERMCO | Three-Phase Pad-Mounted Distribution Transformer (Rev 6/16/26) | https://www.ermco-eci.com/wp-content/uploads/2026/06/ThreePhPadMnt-Final.pdf | 2026-11-24 |

## 4. Evaluation pairs

Each evaluation case compares one specification with one data sheet. The full case list, with expected results, is in `eval/dev_labels.csv`. The held-out cases (`eval/heldout_labels.csv`) are added to the repository after the held-out run (see Section 5).

| ID | Specification | Data sheet | Purpose |
| --- | --- | --- | --- |
| P01 | spec_generator_us_vre.pdf | ds_generator_cummins_c60d6c_60hz.pdf | Matching product; qualified listing wording |
| P02 | spec_generator_us_vre.pdf | ds_generator_cummins_c60d6r_60hz.pdf | Model not on the acceptable list; missing certification; multi-model sheet |
| P03 | spec_generator_in_aiims.pdf | ds_generator_cummins_c2250d5p_50hz.pdf | Prime rating as required; quantity stated two ways; site derating not stated |
| P04 | spec_generator_in_aiims.pdf | ds_generator_cummins_c2250d5s_50hz.pdf | Standby rating offered against a prime requirement; site derating not stated |
| P05 | spec_switchgear_in_iitk.pdf | ds_switchboard_iem_ul891.pdf | US product against Indian 415 V / 50 Hz requirement |
| P06 | spec_switchgear_in_iitk.pdf | ds_switchboard_abb_tmaxlink.pdf | Incomplete product information |
| P07 | spec_transformer_us_snopud.pdf | ds_transformer_cws_750kva_60hz.pdf | Primary connection mismatch; missing sound level |
| P08 | spec_transformer_us_snopud.pdf | ds_transformer_eaton_padmount.pdf | Selecting the correct rating from a catalog |
| P09 | spec_switchgear_in_iitk.pdf | ds_transformer_siemens_geafol_50hz.pdf | Dry-type product against an oil-immersed requirement; merged-cell values |
| P10 | spec_switchgear_in_iitk.pdf | ds_transformer_cws_750kva_60hz.pdf | 60 Hz product against 50 Hz requirement; voltage and rating mismatch |
| H01 | spec_transformer_us_columbus.pdf | ds_transformer_prolecge_padmount.pdf | Held-out |
| H02 | spec_transformer_us_columbus.pdf | ds_transformer_ermco_padmount.pdf | Held-out |

## 5. Test labels (`eval/`)

Expected results for each evaluation pair, prepared by the team from the documents above.

| File | Pairs | Checks | complies | deviates | missing | needs_review | Trap cases |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `dev_labels.csv` | P01–P10 | 49 | 24 | 7 | 9 | 9 | 5 |
| `heldout_labels.csv` | H01–H02 | 26 | published after the held-out run | | | | 3 |

Method:

- Each check records the requirement and the product statement as exact quotes with page numbers. Page numbers are PDF page positions (first page = 1), not the numbers printed in page footers.
- Rows were drafted with AI assistance and then checked. Every quote was matched automatically against the text of its stated page using two text extractors (pdfplumber and pdftotext). Tables with merged cells or mixed columns were checked against the rendered page image. About 30 development rows were reviewed by a team member against the PDF.
- A requirement the data sheet does not address is labelled `missing`. A feature listed only as "available" or "optional" is not treated as standard equipment. Cases that depend on interpretation are labelled `needs_review`.
- Trap cases cover situations where a confident answer would be wrong, such as qualified listing wording, a quantity stated two ways, a standby rating offered against a prime requirement and values in merged table cells.
- `submitted_model` names the model under test when a data sheet covers several models. It is blank for catalogs and product-family sheets.
- The held-out labels are kept out of the repository until the held-out run, so they cannot influence development.

## 6. Synthetic data

Bids, schedules and submittal logs created for this project. Vendor names are fictional, and each file is marked "SYNTHETIC SAMPLE FOR HACKATHON".

| File | Type | Based on | Created | Notes |
| --- | --- | --- | --- | --- |
| – | – | – | – | – |

## 7. Usage

The documents are used only to test SpecCheck for the Kaya AI Grand Challenge. Each finding produced by SpecCheck cites the source file, page number and an exact quote. Copyright remains with the original publishers.
