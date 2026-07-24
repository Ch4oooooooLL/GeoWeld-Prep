# HyperMesh 焊缝几何验收清单

1. Start GeoWeld Prep with `run_geoweld.cmd`, create a project, and import the source STEP.
2. Review the candidate list and confirm each T/对接/搭接 candidate has associated parts, path, evidence and confidence.
3. Confirm rejected or ignored candidates are not exported.
4. Export the single `model_complete.step`, which contains the source assembly and `SEAM`.
5. In HyperMesh 2019, import the complete STEP with the model unit set to `mm`.
6. Confirm the source components and each named `SEAM_<type>_...` surface are present.
7. Visually verify position, orientation, boundary closure, absence of self-intersection and absence of unrelated geometry penetration.
8. Record import warnings and any weld-surface quality failures.

Automated OCCT round-trip tests validate that weld STEP can be written and read again. HyperMesh import is a release acceptance step because it requires a live HyperMesh installation and cannot be replaced by the automated test. Mesh generation, Connector, Tcl automation and general CAD cleanup are outside this project.

For a non-interactive HyperMesh 2019 check, set `GEOWELD_STEP`, `GEOWELD_HM_OUTPUT`, and `GEOWELD_HM_RESULT`, then run:

```powershell
& 'C:\Program Files\Altair\2019\hm\bin\win64\hmbatch.exe' -tcl .\scripts\hypermesh_v0_acceptance.tcl
```

The existing script imports a STEP, requires at least one solid or surface, records entity counts, and saves an `.hm` database for baseline follow-up. It does not perform weld recognition or weld-surface creation; those remain part of the next implementation stage.
