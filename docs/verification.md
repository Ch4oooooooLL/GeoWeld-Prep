# 基础几何通道验证记录

Verification date: 2026-07-18

## Portable environment

- Runtime: project-local Python Embedded 3.11.9
- Interpreter: `runtime/python/python.exe`
- Dependencies: locked project-local packages from `requirements/dev.txt`
- System Python is rejected by the application bootstrap unless explicitly enabled for development.

## Automated checks

- Ruff: pass
- Pytest: 5 passed
- STEP import: pass
- Stable UID/fingerprint: pass
- BREP source/working/part cache: pass
- SQLite save/reopen: pass
- OCP tessellation: pass
- STEP/XDE export: pass
- Exported STEP reload: pass
- Native PySide6/VTK window smoke test: pass
- VTK render and PNG screenshot: pass

## HyperMesh 2019 基础导入验收

Executed with `C:\Program Files\Altair\2019\hm\bin\win64\hmbatch.exe` against the two-part sample exported by GeoWeld Prep. This validates the supporting STEP exchange path only; it does not represent completion of weld detection or weld-surface creation.

```text
HMBATCH_EXIT=0
status=PASS
message=STEP imported and HM database saved
solids=2
surfaces=10
components=2
```

The saved validation database is generated at `build/hm_acceptance/exports/hypermesh_v0_acceptance.hm`. This proves the supporting STEP is accepted by HyperMesh 2019. Weld-specific visual comparison, surface quality checks and production-model regression remain required for a formal release.
