kind: fix

- SirisGym is called SETSTRA in SirisAI's answers and reports
- Chat replies no longer wait for the server's temperature sensors, which take up to half a second to answer on some
  machines. They're read in the background and the last reading is used. This is also what kept failing the tests now
  and then.
