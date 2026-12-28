#!/bin/sh
kill -INT "$LIM_TEST_PID" $$
echo agent >"$AGENT_ENDED"
