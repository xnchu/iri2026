cmake_minimum_required(VERSION 3.14...3.27)

project(iri2026
LANGUAGES Fortran
DESCRIPTION "IRI-2026 command line driver"
HOMEPAGE_URL https://github.com/xnchu/iri2026
)
enable_testing()

option(BUILD_TESTING "build tests")

# gfortran compiles without optimisation by default. Any choice of the user (build type, or flags
# in CMAKE_Fortran_FLAGS or FFLAGS) is left alone, and so are the defaults of other compilers.
# CMake initialises CMAKE_Fortran_FLAGS from FFLAGS, and CMAKE_BUILD_TYPE from the environment
# only since version 3.22.
if(CMAKE_Fortran_COMPILER_ID STREQUAL "GNU"
   AND NOT CMAKE_CONFIGURATION_TYPES
   AND "${CMAKE_BUILD_TYPE}$ENV{CMAKE_BUILD_TYPE}" STREQUAL ""
   AND "${CMAKE_Fortran_FLAGS}$ENV{FFLAGS}" STREQUAL "")
  add_compile_options(-O2)
endif()

# --- main program

add_subdirectory(src)

add_executable(iri2026_driver src/iri_driver.f90 $<TARGET_OBJECTS:iri>)
set_property(TARGET iri2026_driver PROPERTY RUNTIME_OUTPUT_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR})

if(BUILD_TESTING)

add_executable(test_iri src/test.f90 $<TARGET_OBJECTS:iri>)
add_test(NAME IRI COMMAND test_iri WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}/data)

endif()
