# Policy documents

One document is set up so far:

| Document | UIN | Source |
|---|---|---|
| SBI Life – eShield Next (50 pages, Form 729) | 111N132V02 | https://corpweb.sbilife.co.in/eshield-next-policy-document-v02 |

It is SBI Life's document, so the PDF is not committed. On a new machine, save it here as `111N132_V02.pdf` and run
`make ingest`. **Its "sold from" date (2025-07-18) is a placeholder**: the document does not say when V02 went on
sale, so this is the date the PDF was made. Correct it in `metadata.csv`.

Two ways to add more:

- **In the app:** sign in as Admin, open **Documents** and drop the PDFs in. The UIN, document ID and version are
  read from the PDF where possible.
- **In bulk:** put the PDFs here with a `metadata.csv`, then run `make ingest`. Columns:
  `file,doc_id,title,product_line,branch,uin,version,effective_from,effective_to`

`effective_from` / `effective_to` are the dates between which the version was **sold**. A life policy keeps the terms
it was issued with, so the app picks the version by the policy's start date, not by the date of the claim.

PDFs in this folder are ignored by git.
