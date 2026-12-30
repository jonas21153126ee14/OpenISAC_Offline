cmake_minimum_required(VERSION 3.18)
project(OpenISAC CXX)

# Keep the original flat build layout while reserving one directory for datasets and logs.
file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/data")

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
    OFF
)
option(
    OPENISAC_BUILD_UHD_RF_TESTS
    "Build RF reset integration tests using libuhd and a virtual test device (Linux)"
    OFF
)
find_package(Threads REQUIRED)

add_library(OpenISACPowerControl STATIC
    src/power_control/CsiFeedback.cpp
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
add_executable(SensingExperimentPlan src/power_control/SensingExperimentPlan.cpp)
target_link_libraries(SensingExperimentPlan PRIVATE OpenISACPowerControl)
if(MSVC)
    target_compile_options(OpenISACPowerControl PRIVATE /W4 /permissive-)
else()
    target_compile_options(OpenISACPowerControl PRIVATE -Wall -Wextra -Wpedantic)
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
    add_executable(TimedBsRxUnit tests/TimedBsRxTest.cpp)
    target_include_directories(TimedBsRxUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    add_test(NAME TimedBsRxUnit COMMAND TimedBsRxUnit)
    add_executable(CsiFeedbackUnit src/power_control/CsiFeedbackTest.cpp)
    add_executable(CsiSelectionBenchmark src/power_control/CsiSelectionBenchmark.cpp)
    target_link_libraries(CsiSelectionBenchmark PRIVATE OpenISACPowerControl)
    target_link_libraries(CsiFeedbackUnit PRIVATE OpenISACPowerControl)
    add_test(NAME CsiFeedbackUnit COMMAND CsiFeedbackUnit)
    add_executable(SensingReceiverUnit src/SensingReceiverTest.cpp)
    target_include_directories(SensingReceiverUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    if(NOT MSVC)
        target_compile_options(SensingReceiverUnit PRIVATE -O3 -ffast-math)
    endif()
    add_test(NAME SensingReceiverUnit COMMAND SensingReceiverUnit)
    add_executable(SensingReceiverRecordingUnit src/offline/SensingReceiverRecordingTest.cpp)
    target_link_libraries(SensingReceiverRecordingUnit PRIVATE OpenISACOfflineIO)
    add_test(NAME SensingReceiverRecordingUnit COMMAND SensingReceiverRecordingUnit)
    add_executable(SensingExperimentUnit src/power_control/SensingExperimentTest.cpp)
    target_link_libraries(SensingExperimentUnit PRIVATE OpenISACPowerControl)
    add_test(NAME SensingExperimentUnit COMMAND SensingExperimentUnit)
    add_executable(CpuAffinityUnit src/CpuAffinityTest.cpp)
    target_include_directories(CpuAffinityUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    target_link_libraries(CpuAffinityUnit PRIVATE Threads::Threads)
    add_test(NAME CpuAffinityUnit COMMAND CpuAffinityUnit)
    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        add_test(NAME CpuAffinityAutoLinux COMMAND CpuAffinityUnit auto)
        add_test(NAME CpuAffinityManualLinux COMMAND CpuAffinityUnit manual)
        add_test(NAME CpuAffinityBsLinux COMMAND CpuAffinityUnit bs)
        set_tests_properties(CpuAffinityAutoLinux CpuAffinityManualLinux PROPERTIES TIMEOUT 30)
    endif()
    add_executable(CaptureQueueUnit src/offline/CaptureQueueTest.cpp)
    target_include_directories(CaptureQueueUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    target_link_libraries(CaptureQueueUnit PRIVATE Threads::Threads)
    add_test(NAME CaptureQueueUnit COMMAND CaptureQueueUnit)
    add_executable(RawRxRecordingUnit src/offline/RawRxRecordingTest.cpp)
    target_link_libraries(RawRxRecordingUnit PRIVATE OpenISACOfflineIO)
    add_test(NAME RawRxRecordingUnit COMMAND RawRxRecordingUnit)
    set_tests_properties(CaptureQueueUnit PROPERTIES TIMEOUT 30)
    add_executable(ClockTrackingUnit src/ClockTrackingTest.cpp)
    target_include_directories(ClockTrackingUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    add_test(NAME ClockTrackingUnit COMMAND ClockTrackingUnit)
    add_executable(
        ConstellationModemUnit
        src/power_control/ConstellationModemTest.cpp
    )
    target_link_libraries(ConstellationModemUnit PRIVATE OpenISACPowerControl)
    add_test(NAME ConstellationModemUnit COMMAND ConstellationModemUnit)
    # Explicit benchmark target; timings are never used as a flaky CTest gate.
    add_executable(IdleSymbolBenchmark tests/benchmark_idle_cache.cpp)
    target_link_libraries(IdleSymbolBenchmark PRIVATE OpenISACPowerControl)

    add_executable(ConstellationDebugUnit src/ConstellationDebugTest.cpp)
    target_link_libraries(ConstellationDebugUnit PRIVATE OpenISACPowerControl)
    if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(ConstellationDebugUnit PRIVATE -ffast-math)
    endif()
    add_test(NAME ConstellationDebugUnit COMMAND ConstellationDebugUnit)

    add_executable(
        PowerControlRuntimeUnit
        src/power_control/Phase3BsControllerTest.cpp
    )
    target_link_libraries(PowerControlRuntimeUnit PRIVATE OpenISACPowerControl)
    add_test(NAME PowerControlRuntimeUnit COMMAND PowerControlRuntimeUnit)
    add_executable(PowerControlOptimizerUnit
        src/power_control/Phase2OptimizerTest.cpp
        src/power_control/Constellation.cpp
        src/power_control/AllocationPlan.cpp)
    target_include_directories(PowerControlOptimizerUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    add_test(NAME PowerControlOptimizerUnit COMMAND PowerControlOptimizerUnit)

    add_executable(AnnouncementOnlyUnit src/power_control/AnnouncementOnlyTest.cpp)
    target_link_libraries(AnnouncementOnlyUnit PRIVATE OpenISACPowerControl)
    add_test(NAME AnnouncementOnlyUnit COMMAND AnnouncementOnlyUnit)

    add_executable(
        LdpcPacketFlagsUnit
        src/offline/LdpcPacketFlagsTest.cpp
    )
    target_include_directories(LdpcPacketFlagsUnit PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/include
    )
    add_test(NAME LdpcPacketFlagsUnit COMMAND LdpcPacketFlagsUnit)

    add_executable(RfStateRestorerUnit src/offline/RfStateRestorerTest.cpp)
    target_include_directories(RfStateRestorerUnit PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    add_test(NAME RfStateRestorerUnit COMMAND RfStateRestorerUnit)
endif()

if(OPENISAC_BUILD_UHD_RF_TESTS)
    enable_testing()
    add_subdirectory(tests/uhd_rf)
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
option(OPENISAC_ENABLE_TIMING_FAULT_INJECTION "Enable simulator-only modulation stall test hooks" OFF)
add_executable(BS
    ${OPENISAC_SRC_DIR}/BS.cpp
    ${OPENISAC_SRC_DIR}/SensingChannel.cpp
    ${OPENISAC_SRC_DIR}/UhdBackend.cpp
    ${OPENISAC_SRC_DIR}/SimBackend.cpp
    ${OPENISAC_SRC_DIR}/AsyncLogger.cpp
    ${OPENISAC_SRC_DIR}/LDPCCodec.cpp
    ${OPENISAC_SRC_DIR}/LDPC5041008SIMD.cpp
)
if(OPENISAC_ENABLE_TIMING_FAULT_INJECTION)
    target_compile_definitions(BS PRIVATE OPENISAC_TIMING_FAULT_INJECTION=1)
endif()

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

#===========================================================
# Installation Rules
#===========================================================
if(OPENISAC_BUILD_OFFLINE_TESTS)
    add_executable(LdpcWorkerStartupUnit src/LdpcWorkerStartupTest.cpp
        src/LDPCCodec.cpp src/LDPC5041008SIMD.cpp src/AsyncLogger.cpp)
    target_include_directories(LdpcWorkerStartupUnit PRIVATE $<TARGET_PROPERTY:BS,INCLUDE_DIRECTORIES>)
    target_link_libraries(LdpcWorkerStartupUnit PRIVATE $<TARGET_PROPERTY:BS,LINK_LIBRARIES>)
    target_compile_options(LdpcWorkerStartupUnit PRIVATE ${COMMON_COMPILE_OPTIONS})
    add_test(NAME LdpcWorkerStartupUnit COMMAND LdpcWorkerStartupUnit)
    add_test(NAME LdpcWorkerStartupInt16 COMMAND LdpcWorkerStartupUnit int16)
    set_tests_properties(LdpcWorkerStartupUnit LdpcWorkerStartupInt16 PROPERTIES TIMEOUT 90
        ENVIRONMENT "OPENISAC_ASSET_DIR=${CMAKE_CURRENT_SOURCE_DIR};MALLOC_PERTURB_=165")
    set_tests_properties(LdpcWorkerStartupInt16 PROPERTIES SKIP_RETURN_CODE 77)
    add_executable(OneShotMixedVerificationUnit tests/OneShotMixedVerification.cpp
        src/LDPCCodec.cpp src/LDPC5041008SIMD.cpp src/AsyncLogger.cpp)
    target_include_directories(OneShotMixedVerificationUnit PRIVATE $<TARGET_PROPERTY:BS,INCLUDE_DIRECTORIES>)
    target_link_libraries(OneShotMixedVerificationUnit PRIVATE $<TARGET_PROPERTY:BS,LINK_LIBRARIES>)
    target_compile_options(OneShotMixedVerificationUnit PRIVATE ${COMMON_COMPILE_OPTIONS})
    add_test(NAME OneShotMixedVerificationUnit COMMAND OneShotMixedVerificationUnit)
    set_tests_properties(OneShotMixedVerificationUnit PROPERTIES TIMEOUT 90
        ENVIRONMENT "OPENISAC_ASSET_DIR=${CMAKE_CURRENT_SOURCE_DIR}")
    add_executable(ClockAcquisitionUnit src/ClockAcquisitionTest.cpp src/AsyncLogger.cpp)
    add_executable(MTIFilterUnit src/MTIFilterTest.cpp src/AsyncLogger.cpp)
    target_compile_options(MTIFilterUnit PRIVATE ${COMMON_COMPILE_OPTIONS} -ffast-math)
    target_include_directories(MTIFilterUnit PRIVATE ${OPENISAC_INCLUDE_DIR}
        ${FFTW3f_INCLUDE_DIRS} ${YAMLCPP_INCLUDE_DIRS} ${OPENISAC_ZMQ_INCLUDE_DIRS})
    target_link_libraries(MTIFilterUnit PRIVATE OpenISACPowerControl
        ${FFTW3f_LIBRARIES} ${OPENISAC_YAMLCPP_TARGET} ${YAMLCPP_LIBRARIES}
        ${OPENISAC_ZMQ_LINK} Threads::Threads OpenMP::OpenMP_CXX)
    add_test(NAME MTIFilterUnit COMMAND MTIFilterUnit)
    add_executable(SensingCfarUnit src/SensingCfarTest.cpp src/AsyncLogger.cpp)
    target_compile_options(SensingCfarUnit PRIVATE ${COMMON_COMPILE_OPTIONS} -ffast-math)
    target_include_directories(SensingCfarUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,INCLUDE_DIRECTORIES>)
    target_link_libraries(SensingCfarUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,LINK_LIBRARIES>)
    add_test(NAME SensingCfarUnit COMMAND SensingCfarUnit)
    add_executable(MicroDopplerUnit src/MicroDopplerTest.cpp src/AsyncLogger.cpp)
    target_compile_options(MicroDopplerUnit PRIVATE ${COMMON_COMPILE_OPTIONS} -ffast-math)
    target_include_directories(MicroDopplerUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,INCLUDE_DIRECTORIES>)
    target_link_libraries(MicroDopplerUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,LINK_LIBRARIES>)
    add_test(NAME MicroDopplerUnit COMMAND MicroDopplerUnit)
    add_executable(DcNullOfdmUnit src/DcNullOfdmTest.cpp src/AsyncLogger.cpp)
    target_compile_options(DcNullOfdmUnit PRIVATE ${COMMON_COMPILE_OPTIONS})
    target_include_directories(DcNullOfdmUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,INCLUDE_DIRECTORIES>)
    target_link_libraries(DcNullOfdmUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,LINK_LIBRARIES>)
    add_test(NAME DcNullOfdmUnit COMMAND DcNullOfdmUnit)
    add_executable(IdleTxFallbackUnit src/IdleTxFallbackTest.cpp src/AsyncLogger.cpp)
    target_compile_options(IdleTxFallbackUnit PRIVATE ${COMMON_COMPILE_OPTIONS})
    target_include_directories(IdleTxFallbackUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,INCLUDE_DIRECTORIES>)
    target_link_libraries(IdleTxFallbackUnit PRIVATE $<TARGET_PROPERTY:MTIFilterUnit,LINK_LIBRARIES>)
    add_test(NAME IdleTxFallbackUnit COMMAND IdleTxFallbackUnit)
    target_include_directories(ClockAcquisitionUnit PRIVATE ${OPENISAC_INCLUDE_DIR}
        ${FFTW3f_INCLUDE_DIRS} ${YAMLCPP_INCLUDE_DIRS} ${OPENISAC_ZMQ_INCLUDE_DIRS})
    target_link_libraries(ClockAcquisitionUnit PRIVATE OpenISACPowerControl
        ${FFTW3f_LIBRARIES} ${OPENISAC_YAMLCPP_TARGET} ${YAMLCPP_LIBRARIES}
        ${OPENISAC_ZMQ_LINK} Threads::Threads OpenMP::OpenMP_CXX)
    add_test(NAME ClockAcquisitionUnit COMMAND ClockAcquisitionUnit)
endif()
set(INSTALL_TARGETS BS UE)

install(TARGETS ${INSTALL_TARGETS}
    RUNTIME DESTINATION bin
)
