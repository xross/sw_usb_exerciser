############
Test results
############

This page gives the results of the last pytest run and the link from each
test case to its test specification. ``xmosdoc`` reads the results from
``tests/pytest_result.xml``.

***************
Run information
***************

.. include:: ../../tests/pytest_result.inc
   :end-before: .. hardware-sessions

*******
Summary
*******

.. needpie:: Test case results
   :labels: passed, skipped, expected failure, unexpected pass, failed
   :colors: #05c46b, #ffc048, #a55eea, #0fbcf9, #ff3f34
   :legend:

   type == "testcase" and result == "passed" and outcome != "xpassed"
   type == "testcase" and result == "skipped" and outcome != "xfailed"
   type == "testcase" and outcome == "xfailed"
   type == "testcase" and outcome == "xpassed"
   type == "testcase" and result in ("failed", "error")

The three tables that follow count the requirements and the test
specifications by their status, then the test cases by their result.

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Status
     - Meaning
   * - Pass
     - All the test cases passed.
   * - Failed
     - One or more test cases failed or had an error.
   * - Partial
     - No test case failed, but one or more were skipped. The totals count
       this status as Skipped.
   * - Not run
     - There is no test case in this run. This includes optional tests
       that were not selected.

.. test-result-summary:: totals
   :separate-xfail:

Results by requirement
======================

A test case counts for each requirement of its test specification, thus
the sum of the rows can be more than the number of test cases.

.. test-result-summary:: requirement
   :sort: document
   :separate-xfail:

Results by test specification
=============================

The last row counts the test cases that have no test specification.

.. test-result-summary:: test-spec
   :sort: document
   :separate-xfail:
   :include-unlinked:
   :unlinked-label: Test cases without a specification

Results by subject
==================

Each row counts the test cases of the test specifications with that tag.

.. test-result-summary:: test-spec-tag
   :sort: document
   :separate-xfail:

**********
Test cases
**********

Each test case, with its result and its test specification. The name in
brackets gives the parameters, which include the sample rate in Hz.

.. needtable::
   :types: testcase
   :columns: case as "Test case", result, outcome, verifies
   :colwidths: 50, 10, 10, 30
   :sort: case
   :style: table

*****************
Hardware sessions
*****************

Each test case on the test bench is one session. A session report contains
the captured packets and the diagnostics of that session. For a session
that passed, the table gives the number of frames that the host compared
with the test signal on all eight channels. The two last columns apply to
the tests that omit IN or OUT transactions: the frames that capture lost,
and the silent frames that the device played.

.. include:: ../../tests/pytest_result.inc
   :start-after: .. hardware-sessions

*********************************************
Results by requirement and test specification
*********************************************

Each requirement follows with its result and its test specifications.
Below each specification is a list of the test cases that did not pass.

.. test-result-summary:: requirement-detail
   :sort: document
   :separate-xfail:

****************
Detailed results
****************

.. test-file:: sw_usb_exerciser pytest results
   :file: tests/pytest_result.xml
   :id: TF_SW_USB_EXERCISER
   :auto_suites:
   :auto_cases:
