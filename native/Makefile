CXX ?= g++
CXXFLAGS ?= -O2
CXXFLAGS += -std=c++17 -Wall -Wextra -Wpedantic -Iinclude

BUILD := build
BIN := $(BUILD)/sarix-frame
TEST_BIN := $(BUILD)/test_frame

all: $(BIN)

$(BUILD):
	mkdir -p $(BUILD)

$(BIN): src/main.cpp src/frame.cpp include/sarix/frame.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) src/main.cpp src/frame.cpp -o $(BIN)

$(TEST_BIN): tests/test_frame.cpp src/frame.cpp include/sarix/frame.hpp | $(BUILD)
	$(CXX) $(CXXFLAGS) tests/test_frame.cpp src/frame.cpp -o $(TEST_BIN)

test: $(BIN) $(TEST_BIN)
	./$(TEST_BIN)
	./tests/run_tests.sh ./$(BIN)

clean:
	rm -rf $(BUILD)

.PHONY: all test clean
