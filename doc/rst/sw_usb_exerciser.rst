##################################################
sw_usb_exerciser: USB Audio regression test report
##################################################

This document is the test plan and the test report for the USB Audio
regression in ``sw_usb_exerciser``. The device under test is the XMOS USB
Audio Reference Design on an XK-AUDIO-316-MC. The USB host is an XCORE
application that uses ``lib_xuh``. It controls the position of each
isochronous transaction and can omit transactions on purpose.

Use these guides to run the tests and interpret the results:

* :doc:`regression` explains how to configure a bench, run the suite
  and find the results.
* :doc:`testbench` describes the equipment, the test signal and the two
  independent checks of each session.
* :doc:`manual` explains how to reuse images, program a custom stream,
  inject faults and check a saved capture.
* :doc:`testplan` gives the requirements for the device and the test
  specifications. Each test specification gives the stimulus, the procedure
  and the pass criteria. It also lists the tests that are planned.
* :doc:`test_results` gives the results of the last run. Each result has a
  link to its test specification, and each test specification has a link to
  its requirements.

A requirement has the status Pass only if all the test cases of its test
specifications passed. Not run shows that a specification has no result. A
planned specification has no automated test, thus its requirement shows
Not run. An optional test also shows Not run unless the run includes it.

.. toctree::
   :maxdepth: 2
   :numbered:

   regression
   testbench
   manual
   testplan
   test_results
