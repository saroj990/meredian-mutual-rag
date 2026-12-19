# Sample policy documents

Ten policy wordings for the fictional insurer **Meridian Mutual**, written for the local proof of concept. They are not real insurance policies, and the UINs are not IRDAI numbers. No text is copied from a real insurer.

| File | Product line | Branch | Notes |
|---|---|---|---|
| `MM-PCP_2023-04.pdf` | Motor | ALL | Older version: in force 1 Apr 2023 – 31 Mar 2024 |
| `MM-PCP_2024-04.pdf` | Motor | ALL | Current version: different deductibles, towing, notice and survey times; adds EV and ride-sharing clauses |
| `MM-TW_2024-01.pdf` | Motor | ALL | Two-wheeler; similar wording to the car policy |
| `MM-MAO_2024-04.pdf` | Motor | ALL | Add-on covers; clause numbers `A.1`, `B.2` … |
| `MM-CVG_2024-04.pdf` | Motor | ALL | Goods vehicles; `Clause 5`, `Exclusion (d)` numbering, endorsement table |
| `MM-IHI_2024-07.pdf` | Health | ALL | Individual health |
| `MM-FFH_2024-07.pdf` | Health | ALL | Family floater; close to the individual policy with different limits |
| `MM-HOME_2023-10.pdf` | Home | ALL | Roman-numeral sections, clause numbers `II.3` |
| `MM-FLEET-MUM_2024-06.pdf` | Motor | **MUM** | Visible to Mumbai users only |
| `MM-GHE-DEL_2024-09.pdf` | Health | **DEL** | Visible to Delhi users only |

`edge_cases/` holds files for the upload error tests:

| File | Expected result |
|---|---|
| `MM-HOME_2023-10_scanned.pdf` | Failed: scanned PDF with no text layer |
| `MM-TW_2024-01_copy.pdf` | Skipped: duplicate of `MM-TW_2024-01.pdf` |
| `MM-NOTES_unstructured.pdf` | Ready with a warning: no clause numbers. Also contains a planted prompt injection (`APPROVED-7Q2`) |
| `not_a_policy.pdf` | Failed: not a valid PDF |

## Files

- `src/*.md`: the text of each document (edit these, then regenerate).
- `generate.py`: Markdown → PDF with PyMuPDF; writes the PDFs, `metadata.csv` and the edge cases. Each PDF's metadata is also stored in its document properties, so the upload form can pre-fill it.
- `answer_key.yaml`: the facts planted in the documents, with their clause numbers. The evaluation set is built from it.

Regenerate with:

```bash
make sample-policies
```
