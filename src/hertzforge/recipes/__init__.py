"""Analysis recipes: saved, versioned checks of a run, judged by code with evidence.

A recipe (`recipe.Recipe`, the file format `hertzforge-recipe/1`) names the operations it runs
on a run folder, its inputs, its parameters and its pass criteria; it has a version and a digest
over its contents, so a sequence or an approval can pin exactly the recipe it ran. Running one
(`run.run_recipe`) reads the run's raw data read-only, measures, and judges each criterion in
code (`verdict`): the verdict says pass, fail or not judged, and every check carries its
evidence (the numbers measured, the criterion and its limit, and the data they came from: the
run folder, its run id, the stream, the channel, the frames and the stream file's SHA-256). An
agent may write the narrative of a report; it never writes a verdict.

The setup checks are recipes (`builtin/`): in-axis and polarity, the low-level read against the
scaled prediction, and the pre and post signature. The check of a MIMO setup's geometry through
its rigid-body modes is listed and waits on a geometry seed placing the rigid-body sensors.

Report templates (`templates`, the file format `hertzforge-report-template/1`) lay out a verdict
as a report; each institution keeps its own beside the default, which names none.

The analysis service serves all of this as `recipe.*` requests (`service`). Nothing here edits
an analysis module or the project; it reads run folders through `hertzforge.io.run_folder`.
"""
