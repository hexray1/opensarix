cmake_minimum_required(VERSION 3.16)
project(opensarix_native_frame CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_library(sarix_frame src/frame.cpp)
target_include_directories(sarix_frame PUBLIC include)
target_compile_options(sarix_frame PRIVATE -Wall -Wextra -Wpedantic)

add_executable(sarix-frame src/main.cpp)
target_link_libraries(sarix-frame PRIVATE sarix_frame)

enable_testing()
add_executable(test_frame tests/test_frame.cpp)
target_link_libraries(test_frame PRIVATE sarix_frame)
add_test(NAME test_frame COMMAND test_frame)
add_test(NAME cli_smoke
  COMMAND ${CMAKE_CURRENT_SOURCE_DIR}/tests/run_tests.sh $<TARGET_FILE:sarix-frame>)
