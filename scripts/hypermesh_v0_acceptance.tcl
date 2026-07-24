# GeoWeld Prep V0 non-interactive HyperMesh import acceptance.
# Required environment variables:
#   GEOWELD_STEP       exported STEP path
#   GEOWELD_HM_OUTPUT  HyperMesh database output path
#   GEOWELD_HM_RESULT  plain-text result path

foreach variable {GEOWELD_STEP GEOWELD_HM_OUTPUT GEOWELD_HM_RESULT} {
    if {![info exists env($variable)] || $env($variable) eq ""} {
        error "Missing environment variable: $variable"
    }
}

set stepFile [file normalize $env(GEOWELD_STEP)]
set hmOutput [file normalize $env(GEOWELD_HM_OUTPUT)]
set resultFile [file normalize $env(GEOWELD_HM_RESULT)]

proc writeResult {path status message solids surfaces components} {
    set handle [open $path w]
    puts $handle "status=$status"
    puts $handle "message=$message"
    puts $handle "solids=$solids"
    puts $handle "surfaces=$surfaces"
    puts $handle "components=$components"
    close $handle
}

if {![file exists $stepFile]} {
    writeResult $resultFile FAIL "STEP file does not exist" 0 0 0
    error "STEP file does not exist: $stepFile"
}

if {[catch {
    *setgeomrefinelevel 1
    *createstringarray 1 ""
    *feinputwithdata2 "#Detect" $stepFile 1 0 -0.01 0 0 1 1 1 0
} importError]} {
    writeResult $resultFile FAIL $importError 0 0 0
    error $importError
}

*createmark solids 1 all
set solidCount [llength [hm_getmark solids 1]]
*createmark surfs 1 all
set surfaceCount [llength [hm_getmark surfs 1]]
*createmark comps 1 all
set componentCount [llength [hm_getmark comps 1]]

if {$solidCount == 0 && $surfaceCount == 0} {
    writeResult $resultFile FAIL "No geometry entities imported" $solidCount $surfaceCount $componentCount
    error "No geometry entities imported from $stepFile"
}

if {[file exists $hmOutput]} {
    file delete -force $hmOutput
}
*writefile $hmOutput 1
writeResult $resultFile PASS "STEP imported and HM database saved" $solidCount $surfaceCount $componentCount
