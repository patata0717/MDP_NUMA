#----------------------------------------------------------------
# Generated CMake target import file for configuration "RelWithDebInfo".
#----------------------------------------------------------------

# Commands may need to know the format version.
set(CMAKE_IMPORT_FILE_VERSION 1)

# Import target "dynamorio" for configuration "RelWithDebInfo"
set_property(TARGET dynamorio APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(dynamorio PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/release/libdynamorio.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdynamorio.so"
  )

list(APPEND _cmake_import_check_targets dynamorio )
list(APPEND _cmake_import_check_files_for_dynamorio "${_IMPORT_PREFIX}/lib64/release/libdynamorio.so" )

# Import target "dynamorio_static" for configuration "RelWithDebInfo"
set_property(TARGET dynamorio_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(dynamorio_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "ASM;C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/release/libdynamorio_static.a"
  )

list(APPEND _cmake_import_check_targets dynamorio_static )
list(APPEND _cmake_import_check_files_for_dynamorio_static "${_IMPORT_PREFIX}/lib64/release/libdynamorio_static.a" )

# Import target "drinjectlib" for configuration "RelWithDebInfo"
set_property(TARGET drinjectlib APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drinjectlib PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/libdrinjectlib.a"
  )

list(APPEND _cmake_import_check_targets drinjectlib )
list(APPEND _cmake_import_check_files_for_drinjectlib "${_IMPORT_PREFIX}/lib64/libdrinjectlib.a" )

# Import target "drdecode" for configuration "RelWithDebInfo"
set_property(TARGET drdecode APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drdecode PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/release/libdrdecode.a"
  )

list(APPEND _cmake_import_check_targets drdecode )
list(APPEND _cmake_import_check_files_for_drdecode "${_IMPORT_PREFIX}/lib64/release/libdrdecode.a" )

# Import target "drlibc" for configuration "RelWithDebInfo"
set_property(TARGET drlibc APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drlibc PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "ASM;C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/libdrlibc.a"
  )

list(APPEND _cmake_import_check_targets drlibc )
list(APPEND _cmake_import_check_files_for_drlibc "${_IMPORT_PREFIX}/lib64/libdrlibc.a" )

# Import target "drmemfuncs" for configuration "RelWithDebInfo"
set_property(TARGET drmemfuncs APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemfuncs PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "ASM;C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/libdrmemfuncs.a"
  )

list(APPEND _cmake_import_check_targets drmemfuncs )
list(APPEND _cmake_import_check_files_for_drmemfuncs "${_IMPORT_PREFIX}/lib64/libdrmemfuncs.a" )

# Import target "drconfiglib" for configuration "RelWithDebInfo"
set_property(TARGET drconfiglib APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drconfiglib PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib64/libdrconfiglib.a"
  )

list(APPEND _cmake_import_check_targets drconfiglib )
list(APPEND _cmake_import_check_files_for_drconfiglib "${_IMPORT_PREFIX}/lib64/libdrconfiglib.a" )

# Import target "drfrontendlib" for configuration "RelWithDebInfo"
set_property(TARGET drfrontendlib APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drfrontendlib PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/bin64/libdrfrontendlib.a"
  )

list(APPEND _cmake_import_check_targets drfrontendlib )
list(APPEND _cmake_import_check_files_for_drfrontendlib "${_IMPORT_PREFIX}/bin64/libdrfrontendlib.a" )

# Import target "drmemtrace_reuse_distance" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_reuse_distance APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_reuse_distance PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_reuse_distance.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_reuse_distance )
list(APPEND _cmake_import_check_files_for_drmemtrace_reuse_distance "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_reuse_distance.a" )

# Import target "drmemtrace_histogram" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_histogram APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_histogram PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_histogram.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_histogram )
list(APPEND _cmake_import_check_files_for_drmemtrace_histogram "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_histogram.a" )

# Import target "drmemtrace_reuse_time" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_reuse_time APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_reuse_time PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_reuse_time.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_reuse_time )
list(APPEND _cmake_import_check_files_for_drmemtrace_reuse_time "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_reuse_time.a" )

# Import target "drmemtrace_basic_counts" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_basic_counts APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_basic_counts PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_basic_counts.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_basic_counts )
list(APPEND _cmake_import_check_files_for_drmemtrace_basic_counts "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_basic_counts.a" )

# Import target "drmemtrace_opcode_mix" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_opcode_mix APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_opcode_mix PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_opcode_mix.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_opcode_mix )
list(APPEND _cmake_import_check_files_for_drmemtrace_opcode_mix "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_opcode_mix.a" )

# Import target "drmemtrace_view" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_view APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_view PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_view.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_view )
list(APPEND _cmake_import_check_files_for_drmemtrace_view "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_view.a" )

# Import target "drmemtrace_func_view" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_func_view APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_func_view PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_func_view.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_func_view )
list(APPEND _cmake_import_check_files_for_drmemtrace_func_view "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_func_view.a" )

# Import target "drmemtrace_simulator" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_simulator APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_simulator PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_simulator.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_simulator )
list(APPEND _cmake_import_check_files_for_drmemtrace_simulator "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_simulator.a" )

# Import target "directory_iterator" for configuration "RelWithDebInfo"
set_property(TARGET directory_iterator APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(directory_iterator PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdirectory_iterator.a"
  )

list(APPEND _cmake_import_check_targets directory_iterator )
list(APPEND _cmake_import_check_files_for_directory_iterator "${_IMPORT_PREFIX}/tools/lib64/release/libdirectory_iterator.a" )

# Import target "drmemtrace_raw2trace" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_raw2trace APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_raw2trace PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_raw2trace.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_raw2trace )
list(APPEND _cmake_import_check_files_for_drmemtrace_raw2trace "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_raw2trace.a" )

# Import target "drmemtrace_analyzer" for configuration "RelWithDebInfo"
set_property(TARGET drmemtrace_analyzer APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmemtrace_analyzer PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_analyzer.a"
  )

list(APPEND _cmake_import_check_targets drmemtrace_analyzer )
list(APPEND _cmake_import_check_files_for_drmemtrace_analyzer "${_IMPORT_PREFIX}/tools/lib64/release/libdrmemtrace_analyzer.a" )

# Import target "drcontainers" for configuration "RelWithDebInfo"
set_property(TARGET drcontainers APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drcontainers PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrcontainers.a"
  )

list(APPEND _cmake_import_check_targets drcontainers )
list(APPEND _cmake_import_check_files_for_drcontainers "${_IMPORT_PREFIX}/ext/lib64/release/libdrcontainers.a" )

# Import target "drmgr" for configuration "RelWithDebInfo"
set_property(TARGET drmgr APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmgr PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrmgr.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrmgr.so"
  )

list(APPEND _cmake_import_check_targets drmgr )
list(APPEND _cmake_import_check_files_for_drmgr "${_IMPORT_PREFIX}/ext/lib64/release/libdrmgr.so" )

# Import target "drmgr_static" for configuration "RelWithDebInfo"
set_property(TARGET drmgr_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drmgr_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrmgr_static.a"
  )

list(APPEND _cmake_import_check_targets drmgr_static )
list(APPEND _cmake_import_check_files_for_drmgr_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrmgr_static.a" )

# Import target "drx" for configuration "RelWithDebInfo"
set_property(TARGET drx APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drx PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrx.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrx.so"
  )

list(APPEND _cmake_import_check_targets drx )
list(APPEND _cmake_import_check_files_for_drx "${_IMPORT_PREFIX}/ext/lib64/release/libdrx.so" )

# Import target "drx_static" for configuration "RelWithDebInfo"
set_property(TARGET drx_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drx_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrx_static.a"
  )

list(APPEND _cmake_import_check_targets drx_static )
list(APPEND _cmake_import_check_files_for_drx_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrx_static.a" )

# Import target "drwrap" for configuration "RelWithDebInfo"
set_property(TARGET drwrap APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drwrap PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrwrap.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrwrap.so"
  )

list(APPEND _cmake_import_check_targets drwrap )
list(APPEND _cmake_import_check_files_for_drwrap "${_IMPORT_PREFIX}/ext/lib64/release/libdrwrap.so" )

# Import target "drwrap_static" for configuration "RelWithDebInfo"
set_property(TARGET drwrap_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drwrap_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "ASM;C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrwrap_static.a"
  )

list(APPEND _cmake_import_check_targets drwrap_static )
list(APPEND _cmake_import_check_files_for_drwrap_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrwrap_static.a" )

# Import target "drreg" for configuration "RelWithDebInfo"
set_property(TARGET drreg APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drreg PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrreg.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrreg.so"
  )

list(APPEND _cmake_import_check_targets drreg )
list(APPEND _cmake_import_check_files_for_drreg "${_IMPORT_PREFIX}/ext/lib64/release/libdrreg.so" )

# Import target "drreg_static" for configuration "RelWithDebInfo"
set_property(TARGET drreg_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drreg_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrreg_static.a"
  )

list(APPEND _cmake_import_check_targets drreg_static )
list(APPEND _cmake_import_check_files_for_drreg_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrreg_static.a" )

# Import target "drbbdup" for configuration "RelWithDebInfo"
set_property(TARGET drbbdup APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drbbdup PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrbbdup.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrbbdup.so"
  )

list(APPEND _cmake_import_check_targets drbbdup )
list(APPEND _cmake_import_check_files_for_drbbdup "${_IMPORT_PREFIX}/ext/lib64/release/libdrbbdup.so" )

# Import target "drbbdup_static" for configuration "RelWithDebInfo"
set_property(TARGET drbbdup_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drbbdup_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrbbdup_static.a"
  )

list(APPEND _cmake_import_check_targets drbbdup_static )
list(APPEND _cmake_import_check_files_for_drbbdup_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrbbdup_static.a" )

# Import target "drsyms" for configuration "RelWithDebInfo"
set_property(TARGET drsyms APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drsyms PROPERTIES
  IMPORTED_LINK_DEPENDENT_LIBRARIES_RELWITHDEBINFO "dynamorio"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrsyms.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrsyms.so"
  )

list(APPEND _cmake_import_check_targets drsyms )
list(APPEND _cmake_import_check_files_for_drsyms "${_IMPORT_PREFIX}/ext/lib64/release/libdrsyms.so" )

# Import target "drsyms_static" for configuration "RelWithDebInfo"
set_property(TARGET drsyms_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drsyms_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C;CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrsyms_static.a"
  )

list(APPEND _cmake_import_check_targets drsyms_static )
list(APPEND _cmake_import_check_files_for_drsyms_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrsyms_static.a" )

# Import target "drutil" for configuration "RelWithDebInfo"
set_property(TARGET drutil APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drutil PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrutil.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrutil.so"
  )

list(APPEND _cmake_import_check_targets drutil )
list(APPEND _cmake_import_check_files_for_drutil "${_IMPORT_PREFIX}/ext/lib64/release/libdrutil.so" )

# Import target "drutil_static" for configuration "RelWithDebInfo"
set_property(TARGET drutil_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drutil_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrutil_static.a"
  )

list(APPEND _cmake_import_check_targets drutil_static )
list(APPEND _cmake_import_check_files_for_drutil_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrutil_static.a" )

# Import target "drcovlib" for configuration "RelWithDebInfo"
set_property(TARGET drcovlib APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drcovlib PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrcovlib.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrcovlib.so"
  )

list(APPEND _cmake_import_check_targets drcovlib )
list(APPEND _cmake_import_check_files_for_drcovlib "${_IMPORT_PREFIX}/ext/lib64/release/libdrcovlib.so" )

# Import target "drcovlib_static" for configuration "RelWithDebInfo"
set_property(TARGET drcovlib_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drcovlib_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrcovlib_static.a"
  )

list(APPEND _cmake_import_check_targets drcovlib_static )
list(APPEND _cmake_import_check_files_for_drcovlib_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrcovlib_static.a" )

# Import target "drstatecmp" for configuration "RelWithDebInfo"
set_property(TARGET drstatecmp APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drstatecmp PROPERTIES
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrstatecmp.so"
  IMPORTED_SONAME_RELWITHDEBINFO "libdrstatecmp.so"
  )

list(APPEND _cmake_import_check_targets drstatecmp )
list(APPEND _cmake_import_check_files_for_drstatecmp "${_IMPORT_PREFIX}/ext/lib64/release/libdrstatecmp.so" )

# Import target "drstatecmp_static" for configuration "RelWithDebInfo"
set_property(TARGET drstatecmp_static APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(drstatecmp_static PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "C"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/ext/lib64/release/libdrstatecmp_static.a"
  )

list(APPEND _cmake_import_check_targets drstatecmp_static )
list(APPEND _cmake_import_check_files_for_drstatecmp_static "${_IMPORT_PREFIX}/ext/lib64/release/libdrstatecmp_static.a" )

# Commands beyond this point should not need to know the version.
set(CMAKE_IMPORT_FILE_VERSION)
