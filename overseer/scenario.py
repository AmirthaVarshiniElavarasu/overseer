"""
overseer/scenario.py — what happens on each of the 21 simulated days.
Project Helix: 500-bed tertiary care hospital, Pune. Commissioning 1 June 2027.
A fixed script, so no random choices are made here. All content is synthetic.
"""
DAYS = 21

# Structured notices from the project itself: (day, new energization date).
ENERGIZATION_CHANGES = [(19, "2027-07-13")]

# (day, vendor, document name, inline text or None to read data/helix/<name>)
EVENTS = [
    (1,  "TEST-VENDOR-B", "submittal_B_hvac.txt",       None),
    (3,  "TEST-VENDOR-D", "submittal_D_bms.txt",        None),
    (5,  "TEST-VENDOR-A", "quote_A_lifts.txt",          None),
    (7,  "TEST-VENDOR-E", "quote_E_electrical.txt",     None),
    (9,  "TEST-VENDOR-C", "warranty_C_genset.txt",      None),
    (12, "TEST-VENDOR-F", "email_F_reply.txt",          None),
    (14, "TEST-VENDOR-E", "email_E_price.txt",
     "The revised contract value for LT switchgear supply and installation is\n"
     "INR 16,20,00,000. This revision reflects the increase in copper prices\n"
     "beyond the 8% threshold stated in our original quotation."),
    (17, "TEST-VENDOR-D", "email_D_delivery.txt",
     "We wish to advise that installation of the BMS central server is now expected\n"
     "sometime in early Q2 2027, subject to availability of server hardware\n"
     "from our component suppliers."),
]
