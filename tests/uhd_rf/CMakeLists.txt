cmake_minimum_required(VERSION 3.18)
project(OpenISACUhdRfRegression LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
find_package(UHD REQUIRED)
find_package(Threads REQUIRED)
enable_testing()

get_filename_component(OPENISAC_ROOT "${CMAKE_CURRENT_LIST_DIR}/../.." ABSOLUTE)
# The override is used only by the mutation runner, on a generated source copy.
set(OPENISAC_UHD_BACKEND_SOURCE "${OPENISAC_ROOT}/src/UhdBackend.cpp" CACHE FILEPATH
    "Production backend source compiled into the regression executable")
add_executable(UhdRfIntegration UhdRfIntegration.cpp "${OPENISAC_UHD_BACKEND_SOURCE}")
target_include_directories(UhdRfIntegration PRIVATE "${OPENISAC_ROOT}/include" ${UHD_INCLUDE_DIRS})
target_link_libraries(UhdRfIntegration PRIVATE ${UHD_LIBRARIES} Threads::Threads)
target_compile_options(UhdRfIntegration PRIVATE -Wall -Wextra -Wpedantic)
add_test(NAME UhdRfIntegration COMMAND UhdRfIntegration)
set_tests_properties(UhdRfIntegration PROPERTIES TIMEOUT 60)

# Loaded only through an explicit UHD_MODULE_PATH for full application tests.
add_library(OpenIsacRfAudit MODULE OriginalAppRfModule.cpp)
target_include_directories(OpenIsacRfAudit PRIVATE "${OPENISAC_ROOT}/include" ${UHD_INCLUDE_DIRS})
target_link_libraries(OpenIsacRfAudit PRIVATE ${UHD_LIBRARIES} Threads::Threads)
target_compile_options(OpenIsacRfAudit PRIVATE -Wall -Wextra -Wpedantic)
