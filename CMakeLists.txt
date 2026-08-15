cmake_minimum_required(VERSION 3.18)
project(OpenISAC CXX)

# Keep the original flat build layout while reserving one directory for logs.
file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/run")

if(POLICY CMP0167)
    cmake_policy(SET CMP0167 OLD)
endif()

if(APPLE)
    # Help CMake discover common Homebrew/MacPorts prefixes on macOS.
    list(PREPEND CMAKE_PREFIX_PATH
        /opt/homebrew
        /opt/homebrew/opt/libomp
        /opt/local
        /usr/local
    )
endif()

# Set C++ standard
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Dependency-free Offline Dataset I/O. This target is intentionally declared
# before the radio/DSP dependencies so Dataset format tests can run on a clean
# C++17 host without UHD, AFF3CT, FFTW, ZeroMQ, or yaml-cpp.
option(
    OPENISAC_OFFLINE_CORE_ONLY
    "Configure only dependency-free Offline Dataset I/O and its tests"
    OFF
)
option(
    OPENISAC_BUILD_OFFLINE_TESTS
    "Build dependency-free Offline Dataset I/O tests"
    ${OPENISAC_OFFLINE_CORE_ONLY}
)
option(
    OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS
    "Build the PowerControlPhase0Tests through PowerControlPhase4Tests executables"
    OFF
)

if(OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS AND NOT OPENISAC_BUILD_OFFLINE_TESTS)
    message(FATAL_ERROR
        "OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS requires "
        "OPENISAC_BUILD_OFFLINE_TESTS=ON"
    )
endif()

find_package(Threads REQUIRED)

add_library(OpenISACPowerControl STATIC
    src/power_control/Constellation.cpp
    src/power_control/AllocationPlan.cpp
    src/power_control/Phase1Modem.cpp
    src/power_control/Phase2Optimizer.cpp
    src/power_control/Phase3BsController.cpp
    src/power_control/Phase4PlanProtocol.cpp
)
target_include_directories(OpenISACPowerControl PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_compile_features(OpenISACPowerControl PUBLIC cxx_std_17)
if(MSVC)
    target_compile_options(OpenISACPowerControl PRIVATE /W4 /permissive-)
else()
    target_compile_options(OpenISACPowerControl PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(
    PowerControlCase2Report
    tools/power_control_case2_report.cpp
)
target_link_libraries(PowerControlCase2Report PRIVATE OpenISACPowerControl)
if(MSVC)
    target_compile_options(PowerControlCase2Report PRIVATE /W4 /permissive-)
else()
    target_compile_options(PowerControlCase2Report PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_library(OpenISACOfflineIO STATIC
    src/offline/BinaryWriter.cpp
    src/offline/NpyWriter.cpp
    src/offline/RecorderManager.cpp
)
target_include_directories(OpenISACOfflineIO PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_compile_features(OpenISACOfflineIO PUBLIC cxx_std_17)
target_link_libraries(OpenISACOfflineIO PUBLIC OpenISACPowerControl Threads::Threads)
if(MSVC)
    target_compile_options(OpenISACOfflineIO PRIVATE /W4 /permissive-)
else()
    target_compile_options(OpenISACOfflineIO PRIVATE -Wall -Wextra -Wpedantic)
endif()

if(OPENISAC_BUILD_OFFLINE_TESTS)
    enable_testing()
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)

    add_test(
        NAME OfflinePythonUnit
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            -m unittest discover
            -s ${CMAKE_CURRENT_SOURCE_DIR}/offline/tests
            -p test_*.py
    )
    set_tests_properties(
        OfflinePythonUnit
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )

    # Keep phase-specific test binaries out of the normal build/ directory.
    # Enable this only in a dedicated test build tree.
    if(OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS)
        add_executable(PowerControlPhase0Tests tests/power_control_phase0_tests.cpp)
        target_link_libraries(PowerControlPhase0Tests PRIVATE OpenISACPowerControl)
        if(MSVC)
            target_compile_options(PowerControlPhase0Tests PRIVATE /W4 /permissive-)
        else()
            target_compile_options(PowerControlPhase0Tests PRIVATE -Wall -Wextra -Wpedantic)
        endif()
        add_test(NAME Power_Control_Phase0_CppUnit COMMAND PowerControlPhase0Tests)

        add_executable(PowerControlPhase1Tests tests/power_control_phase1_tests.cpp)
        target_link_libraries(PowerControlPhase1Tests PRIVATE OpenISACPowerControl)
        if(MSVC)
            target_compile_options(PowerControlPhase1Tests PRIVATE /W4 /permissive-)
        else()
            target_compile_options(PowerControlPhase1Tests PRIVATE -Wall -Wextra -Wpedantic)
        endif()
        add_test(NAME Power_Control_Phase1_CppUnit COMMAND PowerControlPhase1Tests)

        add_executable(PowerControlPhase2Tests tests/power_control_phase2_tests.cpp)
        target_link_libraries(PowerControlPhase2Tests PRIVATE OpenISACPowerControl)
        if(MSVC)
            target_compile_options(PowerControlPhase2Tests PRIVATE /W4 /permissive-)
        else()
            target_compile_options(PowerControlPhase2Tests PRIVATE -Wall -Wextra -Wpedantic)
        endif()
        add_test(
            NAME Power_Control_Phase2_CppSimulation
            COMMAND PowerControlPhase2Tests
        )

        add_executable(PowerControlPhase3Tests tests/power_control_phase3_tests.cpp)
        target_link_libraries(PowerControlPhase3Tests PRIVATE OpenISACPowerControl)
        if(MSVC)
            target_compile_options(PowerControlPhase3Tests PRIVATE /W4 /permissive-)
        else()
            target_compile_options(PowerControlPhase3Tests PRIVATE -Wall -Wextra -Wpedantic)
        endif()
        add_test(
            NAME Power_Control_Phase3_BsPipeline
            COMMAND PowerControlPhase3Tests
        )

        add_executable(PowerControlPhase4Tests tests/power_control_phase4_tests.cpp)
        target_link_libraries(PowerControlPhase4Tests PRIVATE OpenISACPowerControl)
        if(MSVC)
            target_compile_options(PowerControlPhase4Tests PRIVATE /W4 /permissive-)
        else()
            target_compile_options(PowerControlPhase4Tests PRIVATE -Wall -Wextra -Wpedantic)
        endif()
        add_test(
            NAME Power_Control_Phase4_PlanHandshake
            COMMAND PowerControlPhase4Tests
        )
    endif()

    # Phase 4 has an explicit target/test in addition to discovery so CMake
    # users can request the replay contract directly and see it by name in CTest.
    add_custom_target(
        OfflineReplayCheck
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            -m unittest offline.tests.test_replay
        WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
        VERBATIM
    )
    add_test(
        NAME OfflineReplayPythonUnit
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            -m unittest offline.tests.test_replay
    )
    set_tests_properties(
        OfflineReplayPythonUnit
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )

    add_executable(OfflineWriterTests tests/offline_writer_tests.cpp)
    target_link_libraries(OfflineWriterTests PRIVATE OpenISACOfflineIO)
    if(MSVC)
        target_compile_options(OfflineWriterTests PRIVATE /W4 /permissive-)
    else()
        target_compile_options(OfflineWriterTests PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    add_test(NAME OfflineWriterCppUnit COMMAND OfflineWriterTests)

    add_executable(OfflineRecorderTests tests/offline_recorder_tests.cpp)
    target_link_libraries(OfflineRecorderTests PRIVATE OpenISACOfflineIO)
    if(MSVC)
        target_compile_options(OfflineRecorderTests PRIVATE /W4 /permissive-)
    else()
        target_compile_options(OfflineRecorderTests PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    add_test(NAME OfflineRecorderCppUnit COMMAND OfflineRecorderTests)

    add_executable(OfflineWriterFixture tests/offline_writer_fixture.cpp)
    target_link_libraries(OfflineWriterFixture PRIVATE OpenISACOfflineIO)
    if(MSVC)
        target_compile_options(OfflineWriterFixture PRIVATE /W4 /permissive-)
    else()
        target_compile_options(OfflineWriterFixture PRIVATE -Wall -Wextra -Wpedantic)
    endif()

    add_test(
        NAME OfflineWriterPythonInterop
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            ${CMAKE_CURRENT_SOURCE_DIR}/offline/tests/verify_cpp_writer_interop.py
            $<TARGET_FILE:OfflineWriterFixture>
    )
    set_tests_properties(
        OfflineWriterPythonInterop
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )

    add_executable(OfflineRecorderFixture tests/offline_recorder_fixture.cpp)
    target_link_libraries(OfflineRecorderFixture PRIVATE OpenISACOfflineIO)
    if(MSVC)
        target_compile_options(OfflineRecorderFixture PRIVATE /W4 /permissive-)
    else()
        target_compile_options(OfflineRecorderFixture PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    add_test(
        NAME OfflineRecorderPythonInterop
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            ${CMAKE_CURRENT_SOURCE_DIR}/offline/tests/verify_cpp_recorder_interop.py
            $<TARGET_FILE:OfflineRecorderFixture>
    )
    set_tests_properties(
        OfflineRecorderPythonInterop
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )

    add_executable(
        OfflineSensingRecorderFixture
        tests/offline_sensing_recorder_fixture.cpp
    )
    target_link_libraries(OfflineSensingRecorderFixture PRIVATE OpenISACOfflineIO)
    if(MSVC)
        target_compile_options(OfflineSensingRecorderFixture PRIVATE /W4 /permissive-)
    else()
        target_compile_options(OfflineSensingRecorderFixture PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    add_test(
        NAME OfflineSensingRecorderPythonInterop
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            ${CMAKE_CURRENT_SOURCE_DIR}/offline/tests/verify_cpp_sensing_recorder_interop.py
            $<TARGET_FILE:OfflineSensingRecorderFixture>
    )
    set_tests_properties(
        OfflineSensingRecorderPythonInterop
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )

    add_test(
        NAME OfflineAnalysisEntrypoints
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            ${CMAKE_CURRENT_SOURCE_DIR}/offline/tests/verify_analysis_entrypoints.py
            $<TARGET_FILE:OfflineRecorderFixture>
            $<TARGET_FILE:OfflineSensingRecorderFixture>
            ${CMAKE_CURRENT_SOURCE_DIR}/scripts/analyze_communication_recording.py
            ${CMAKE_CURRENT_SOURCE_DIR}/scripts/analyze_sensing_recording.py
    )
    set_tests_properties(
        OfflineAnalysisEntrypoints
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )
endif()

if(NOT OPENISAC_OFFLINE_CORE_ONLY AND NOT OPENISAC_BUILD_OFFLINE_TESTS)
    set_target_properties(OpenISACOfflineIO PROPERTIES EXCLUDE_FROM_ALL TRUE)
endif()

if(OPENISAC_OFFLINE_CORE_ONLY)
    message(STATUS "Configuring dependency-free OpenISAC Offline Dataset I/O only")
    return()
endif()

# Find required libraries
find_package(UHD REQUIRED)

set(Boost_NO_BOOST_CMAKE ON)
find_package(Boost 1.66 REQUIRED)

find_package(OpenMP QUIET)
if(NOT OpenMP_CXX_FOUND AND APPLE AND CMAKE_CXX_COMPILER_ID MATCHES "Clang")
    find_path(OPENMP_INCLUDE_DIR
        NAMES omp.h
        HINTS
            /opt/homebrew/opt/libomp/include
            /opt/local/include
            /opt/local/include/libomp
            /usr/local/include
    )
    find_library(OPENMP_LIBRARY
        NAMES omp libomp
        HINTS
            /opt/homebrew/opt/libomp/lib
            /opt/local/lib
            /usr/local/lib
    )
    if(OPENMP_INCLUDE_DIR AND OPENMP_LIBRARY)
        add_library(OpenMP::OpenMP_CXX INTERFACE IMPORTED)
        set_target_properties(OpenMP::OpenMP_CXX PROPERTIES
            INTERFACE_COMPILE_OPTIONS "-Xpreprocessor;-fopenmp"
            INTERFACE_INCLUDE_DIRECTORIES "${OPENMP_INCLUDE_DIR}"
            INTERFACE_LINK_LIBRARIES "${OPENMP_LIBRARY}"
        )
        set(OpenMP_CXX_FOUND TRUE)
    endif()
endif()
if(NOT OpenMP_CXX_FOUND)
    message(FATAL_ERROR "OpenMP support is required. Install libomp and re-run CMake.")
endif()

find_package(PkgConfig QUIET)

set(AFF3CT_SEARCH_ROOTS
    ${AFF3CT_ROOT}
    $ENV{AFF3CT_ROOT}
    $ENV{AFF3CT_DIR}
    /opt/homebrew
    /opt/local
    /usr/local
)
find_package(AFF3CT CONFIG 3.0.2 QUIET
    PATHS ${AFF3CT_SEARCH_ROOTS}
    PATH_SUFFIXES lib/cmake/AFF3CT share/cmake/AFF3CT
)
if(NOT AFF3CT_FOUND)
    message(FATAL_ERROR
        "AFF3CT >= 3.0.2 not found. Install it and re-run CMake with "
        "-DAFF3CT_ROOT=<install-prefix> or -DAFF3CT_DIR=<cmake-config-dir>."
    )
endif()
# Get original header file paths
get_target_property(AFF3CT_INCLUDES aff3ct::aff3ct-shared-lib INTERFACE_INCLUDE_DIRECTORIES)

# Filter out non-existent paths
foreach(INCLUDE_PATH IN LISTS AFF3CT_INCLUDES)
    if(NOT EXISTS "${INCLUDE_PATH}")
        list(REMOVE_ITEM AFF3CT_INCLUDES "${INCLUDE_PATH}")
        message(WARNING "Removed non-existent include path: ${INCLUDE_PATH}")
    endif()
endforeach()

# Reset header file paths
set_target_properties(aff3ct::aff3ct-shared-lib PROPERTIES
    INTERFACE_INCLUDE_DIRECTORIES "${AFF3CT_INCLUDES}"
)

# Find third-party libraries
if(PKG_CONFIG_FOUND)
    pkg_check_modules(LIBDPDK QUIET libdpdk)
endif()

find_package(FFTW3f CONFIG QUIET)
if(NOT FFTW3f_FOUND AND PKG_CONFIG_FOUND)
    pkg_check_modules(FFTW3f QUIET fftw3f)
endif()
if(FFTW3f_FOUND)
    find_library(FFTW3f_LIBRARY
        NAMES fftw3f
        HINTS ${FFTW3f_LIBRARY_DIRS} /opt/homebrew/lib /opt/local/lib /usr/local/lib
    )
    if(FFTW3f_LIBRARY)
        set(FFTW3f_LIBRARIES "${FFTW3f_LIBRARY}")
    endif()
endif()
if(NOT FFTW3f_FOUND)
    find_path(FFTW3f_INCLUDE_DIRS
        NAMES fftw3.h
        HINTS /opt/homebrew/include /opt/local/include /usr/local/include
    )
    find_library(FFTW3f_LIBRARY
        NAMES fftw3f
        HINTS /opt/homebrew/lib /opt/local/lib /usr/local/lib
    )
    if(FFTW3f_INCLUDE_DIRS AND FFTW3f_LIBRARY)
        set(FFTW3f_LIBRARIES "${FFTW3f_LIBRARY}")
        set(FFTW3f_FOUND TRUE)
    endif()
endif()
find_library(FFTW3f_THREADS_LIBRARY
    NAMES fftw3f_threads
    HINTS /opt/homebrew/lib /opt/local/lib /usr/local/lib
)
if(NOT FFTW3f_FOUND OR NOT FFTW3f_THREADS_LIBRARY)
    message(FATAL_ERROR "FFTW3f and fftw3f_threads are required.")
endif()

find_package(yaml-cpp CONFIG QUIET)
if(yaml-cpp_FOUND)
    if(TARGET yaml-cpp::yaml-cpp)
        set(OPENISAC_YAMLCPP_TARGET yaml-cpp::yaml-cpp)
    elseif(TARGET yaml-cpp)
        set(OPENISAC_YAMLCPP_TARGET yaml-cpp)
    endif()
    if(DEFINED YAML_CPP_INCLUDE_DIR)
        set(YAMLCPP_INCLUDE_DIRS "${YAML_CPP_INCLUDE_DIR}")
    endif()
endif()
if(NOT yaml-cpp_FOUND AND PKG_CONFIG_FOUND)
    pkg_check_modules(YAMLCPP QUIET yaml-cpp)
endif()
if(NOT yaml-cpp_FOUND AND NOT YAMLCPP_FOUND)
    find_path(YAMLCPP_INCLUDE_DIRS
        NAMES yaml-cpp/yaml.h
        HINTS
            /opt/homebrew/include
            /opt/local/include
            /usr/local/include
            /opt/homebrew/Cellar/yaml-cpp/0.8.0/include
    )
    find_library(YAMLCPP_LIBRARY
        NAMES yaml-cpp
        HINTS
            /opt/homebrew/lib
            /opt/local/lib
            /usr/local/lib
            /opt/homebrew/Cellar/yaml-cpp/0.8.0/lib
    )
    if(YAMLCPP_INCLUDE_DIRS AND YAMLCPP_LIBRARY)
        set(YAMLCPP_LIBRARIES "${YAMLCPP_LIBRARY}")
        set(YAMLCPP_FOUND TRUE)
    endif()
endif()
if(NOT OPENISAC_YAMLCPP_TARGET AND NOT YAMLCPP_FOUND)
    message(FATAL_ERROR "yaml-cpp is required.")
endif()

# ZeroMQ (Backend <-> Frontend transport: sensing streams + control channel).
# Prefer the cppzmq CMake package (header-only, pulls in libzmq); fall back to
# pkg-config / manual discovery of libzmq + the cppzmq header.
find_package(cppzmq CONFIG QUIET)
if(cppzmq_FOUND AND TARGET cppzmq)
    set(OPENISAC_ZMQ_LINK cppzmq)
    set(OPENISAC_ZMQ_INCLUDE_DIRS "")
else()
    if(PKG_CONFIG_FOUND)
        pkg_check_modules(ZMQ QUIET libzmq)
    endif()
    if(NOT ZMQ_FOUND)
        find_path(ZMQ_INCLUDE_DIRS
            NAMES zmq.hpp zmq.h
            HINTS /usr/include /usr/local/include /opt/homebrew/include /opt/local/include
        )
        find_library(ZMQ_LIBRARY
            NAMES zmq
            HINTS /usr/lib /usr/local/lib /opt/homebrew/lib /opt/local/lib
        )
        if(ZMQ_INCLUDE_DIRS AND ZMQ_LIBRARY)
            set(ZMQ_LIBRARIES "${ZMQ_LIBRARY}")
            set(ZMQ_FOUND TRUE)
        endif()
    endif()
    if(NOT ZMQ_FOUND)
        message(FATAL_ERROR "ZeroMQ (libzmq + cppzmq headers) is required.")
    endif()
    set(OPENISAC_ZMQ_LINK ${ZMQ_LIBRARIES})
    set(OPENISAC_ZMQ_INCLUDE_DIRS ${ZMQ_INCLUDE_DIRS})
endif()
# Check SIMD instruction set support (common optimization)
include(CheckCXXCompilerFlag)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang|Intel")
    check_cxx_compiler_flag("-march=native" COMPILER_SUPPORTS_MARCH_NATIVE)
    check_cxx_compiler_flag("-mavx512f" COMPILER_SUPPORTS_AVX512F)
    check_cxx_compiler_flag("-mavx512dq" COMPILER_SUPPORTS_AVX512DQ)
    check_cxx_compiler_flag("-mavx2" COMPILER_SUPPORTS_AVX2)
    check_cxx_compiler_flag("-mfma" COMPILER_SUPPORTS_FMA)

    set(ARCH_OPTS "")
    if(COMPILER_SUPPORTS_MARCH_NATIVE)
        # -march=native will automatically enable AVX512 if CPU supports it
        list(APPEND ARCH_OPTS "-march=native")
    else()
        # Manual fallback: try AVX512 first, then AVX2
        if(COMPILER_SUPPORTS_AVX512F)
            list(APPEND ARCH_OPTS "-mavx512f")
            if(COMPILER_SUPPORTS_AVX512DQ)
                list(APPEND ARCH_OPTS "-mavx512dq")
            endif()
        elseif(COMPILER_SUPPORTS_AVX2)
            list(APPEND ARCH_OPTS "-mavx2")
        endif()
        if(COMPILER_SUPPORTS_FMA)
            list(APPEND ARCH_OPTS "-mfma")
        endif()
    endif()

    if(ARCH_OPTS)
        add_compile_options(${ARCH_OPTS})
        message(STATUS "Enabled SIMD optimizations: ${ARCH_OPTS}")
    endif()
endif()

# Common compile options
set(COMMON_COMPILE_OPTIONS
    -O3
    -Wall
    -Wextra
    -Wpedantic
    -funroll-loops          # Loop unrolling helps vectorization
    -ftree-vectorize        # Enable auto-vectorization
   #-fopt-info-vec-optimized # Report successful vectorizations (optional)
)

if(CMAKE_CXX_COMPILER_ID MATCHES "Clang")
    list(APPEND COMMON_COMPILE_OPTIONS -Wno-unsupported-floating-point-opt)
endif()

set(OPENISAC_SRC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/src")
set(OPENISAC_INCLUDE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/include")

#===========================================================
# BS Executable
#===========================================================
add_executable(BS
    ${OPENISAC_SRC_DIR}/BS.cpp
    ${OPENISAC_SRC_DIR}/SensingChannel.cpp
    ${OPENISAC_SRC_DIR}/UhdBackend.cpp
    ${OPENISAC_SRC_DIR}/SimBackend.cpp
    ${OPENISAC_SRC_DIR}/AsyncLogger.cpp
    ${OPENISAC_SRC_DIR}/LDPCCodec.cpp
    ${OPENISAC_SRC_DIR}/LDPC5041008SIMD.cpp
)

target_include_directories(BS PRIVATE
    ${UHD_INCLUDE_DIRS}
    ${LIBDPDK_INCLUDE_DIRS}
    ${FFTW3f_INCLUDE_DIRS}
    ${YAMLCPP_INCLUDE_DIRS}
    ${OPENISAC_ZMQ_INCLUDE_DIRS}
    ${OPENISAC_INCLUDE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${Boost_INCLUDE_DIRS}
)

target_link_libraries(BS PRIVATE
    OpenISACOfflineIO
    ${UHD_LIBRARIES}
    Threads::Threads
    OpenMP::OpenMP_CXX
    ${LIBDPDK_LIBRARIES}
    ${FFTW3f_LIBRARIES}
    ${FFTW3f_THREADS_LIBRARY}
    aff3ct::aff3ct-shared-lib
    ${OPENISAC_YAMLCPP_TARGET}
    ${YAMLCPP_LIBRARIES}
    ${OPENISAC_ZMQ_LINK}
    rt
)

target_compile_options(BS PRIVATE
    ${COMMON_COMPILE_OPTIONS}
)

#===========================================================
# UE Executable
#===========================================================
add_executable(UE
    ${OPENISAC_SRC_DIR}/UE.cpp
    ${OPENISAC_SRC_DIR}/SensingChannel.cpp
    ${OPENISAC_SRC_DIR}/UhdBackend.cpp
    ${OPENISAC_SRC_DIR}/SimBackend.cpp
    ${OPENISAC_SRC_DIR}/AsyncLogger.cpp
    ${OPENISAC_SRC_DIR}/LDPCCodec.cpp
    ${OPENISAC_SRC_DIR}/LDPC5041008SIMD.cpp
)

target_include_directories(UE PRIVATE
    ${UHD_INCLUDE_DIRS}
    ${Boost_INCLUDE_DIRS}
    ${FFTW3f_INCLUDE_DIRS}
    ${YAMLCPP_INCLUDE_DIRS}
    ${OPENISAC_ZMQ_INCLUDE_DIRS}
    ${OPENISAC_INCLUDE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}
)

target_link_libraries(UE PRIVATE
    OpenISACOfflineIO
    ${UHD_LIBRARIES}
    ${FFTW3f_LIBRARIES}
    ${FFTW3f_THREADS_LIBRARY}
    Threads::Threads
    OpenMP::OpenMP_CXX
    aff3ct::aff3ct-shared-lib
    ${OPENISAC_YAMLCPP_TARGET}
    ${YAMLCPP_LIBRARIES}
    ${OPENISAC_ZMQ_LINK}
    rt
)

target_compile_options(UE PRIVATE
    ${COMMON_COMPILE_OPTIONS}
    -ffast-math  # UE specific optimization
)

#===========================================================
# ChannelSimulator Executable (run the system without USRP)
#===========================================================
add_executable(ChannelSimulator
    ${OPENISAC_SRC_DIR}/ChannelSimulator.cpp
    ${OPENISAC_SRC_DIR}/AsyncLogger.cpp
)

target_include_directories(ChannelSimulator PRIVATE
    ${UHD_INCLUDE_DIRS}
    ${YAMLCPP_INCLUDE_DIRS}
    ${OPENISAC_ZMQ_INCLUDE_DIRS}
    ${OPENISAC_INCLUDE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${Boost_INCLUDE_DIRS}
)

target_link_libraries(ChannelSimulator PRIVATE
    OpenISACPowerControl
    ${UHD_LIBRARIES}
    Threads::Threads
    OpenMP::OpenMP_CXX
    ${OPENISAC_YAMLCPP_TARGET}
    ${YAMLCPP_LIBRARIES}
    ${OPENISAC_ZMQ_LINK}
    rt
)

target_compile_options(ChannelSimulator PRIVATE
    ${COMMON_COMPILE_OPTIONS}
    -ffast-math  # Enable SIMD vectorization of complex<float> arithmetic
)

if(OPENISAC_BUILD_OFFLINE_TESTS)
    add_executable(ConfigTemplateTests
        tests/config_template_tests.cpp
        ${OPENISAC_SRC_DIR}/AsyncLogger.cpp
    )
    target_include_directories(ConfigTemplateTests PRIVATE
        ${UHD_INCLUDE_DIRS}
        ${Boost_INCLUDE_DIRS}
        ${FFTW3f_INCLUDE_DIRS}
        ${YAMLCPP_INCLUDE_DIRS}
        ${OPENISAC_ZMQ_INCLUDE_DIRS}
        ${OPENISAC_INCLUDE_DIR}
        ${CMAKE_CURRENT_SOURCE_DIR}
    )
    target_link_libraries(ConfigTemplateTests PRIVATE
        OpenISACOfflineIO
        ${UHD_LIBRARIES}
        ${FFTW3f_LIBRARIES}
        Threads::Threads
        OpenMP::OpenMP_CXX
        ${OPENISAC_YAMLCPP_TARGET}
        ${YAMLCPP_LIBRARIES}
        ${OPENISAC_ZMQ_LINK}
        rt
    )
    target_compile_options(ConfigTemplateTests PRIVATE ${COMMON_COMPILE_OPTIONS})
    add_test(
        NAME ConfigTemplatePairs
        COMMAND ConfigTemplateTests
            ${CMAKE_CURRENT_SOURCE_DIR}/config/BS_Sim_Record.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/config/UE_Sim_Record.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/config/BS_N310_Monostatic.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/config/BS_N310_Bistatic.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/config/UE_N310_Bistatic.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/docs/Power_Control/config/Power_Control_Phase1_256QAM.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/docs/Power_Control/config/Power_Control_Phase1_Mixed7.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/docs/Power_Control/config/Power_Control_Phase3_BS_Optimizer.yaml
            ${CMAKE_CURRENT_SOURCE_DIR}/docs/Power_Control/config/Power_Control_Phase4_BS_Dynamic.yaml
    )

    add_executable(SensingRdFixture tests/sensing_rd_fixture.cpp)
    target_include_directories(SensingRdFixture PRIVATE
        ${UHD_INCLUDE_DIRS}
        ${Boost_INCLUDE_DIRS}
        ${FFTW3f_INCLUDE_DIRS}
        ${YAMLCPP_INCLUDE_DIRS}
        ${OPENISAC_ZMQ_INCLUDE_DIRS}
        ${OPENISAC_INCLUDE_DIR}
        ${CMAKE_CURRENT_SOURCE_DIR}
    )
    target_link_libraries(SensingRdFixture PRIVATE
        OpenISACOfflineIO
        ${UHD_LIBRARIES}
        ${FFTW3f_LIBRARIES}
        ${FFTW3f_THREADS_LIBRARY}
        Threads::Threads
        OpenMP::OpenMP_CXX
        aff3ct::aff3ct-shared-lib
        ${OPENISAC_YAMLCPP_TARGET}
        ${YAMLCPP_LIBRARIES}
        ${OPENISAC_ZMQ_LINK}
        rt
    )
    target_compile_options(SensingRdFixture PRIVATE ${COMMON_COMPILE_OPTIONS})
    add_test(
        NAME OfflineSensingRdRuntimeInterop
        COMMAND
            ${Python3_EXECUTABLE}
            -B
            ${CMAKE_CURRENT_SOURCE_DIR}/offline/tests/verify_sensing_rd_interop.py
            $<TARGET_FILE:SensingRdFixture>
    )
    set_tests_properties(
        OfflineSensingRdRuntimeInterop
        PROPERTIES WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    )
endif()

#===========================================================
# Standalone CPU LDPC fixed-point precision benchmark (no CUDA)
#===========================================================
add_executable(LDPCFixedBench tools/ldpc_fixed_bench.cpp)
target_include_directories(LDPCFixedBench PRIVATE
    ${OPENISAC_INCLUDE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}
)
target_link_libraries(LDPCFixedBench PRIVATE
    Threads::Threads
    aff3ct::aff3ct-shared-lib
)
target_compile_options(LDPCFixedBench PRIVATE ${COMMON_COMPILE_OPTIONS})
message(STATUS "CPU target: LDPCFixedBench")

#===========================================================
# Installation Rules
#===========================================================
set(INSTALL_TARGETS BS UE)

install(TARGETS ${INSTALL_TARGETS}
    RUNTIME DESTINATION bin
)
