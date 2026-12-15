# Recorded counts and reference

This reader audits the denominators used for a six-cohort Europarl slice.
It does not reproduce watermark detection, its cutoffs or error rates.

`observations.json` contains the 15 recorded document-count fields for each
of six cohorts. The projection removed all identifiers and other fields,
then sorted the count rows. Repeated counts are intentional: they are
observations of the denominator, not extra documents. Replay rejects any
within-cohort disagreement and reports the six cohort sizes in sorted order.

`reference.json` contains the six separately frozen design counts, each
originally counted as distinct document IDs within one cohort. Replay
compares all six sizes. Neither the underlying corpus nor the document IDs
are included. Counts across cohorts are not a count of unique documents.
