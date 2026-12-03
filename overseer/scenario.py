"""
overseer/scenario.py — what happens on each of the 21 simulated days.
A fixed script, so no random choices are made here. All content is synthetic.
"""
DAYS = 21

# Structured notices from the project itself: (day, new energization date).
ENERGIZATION_CHANGES = [(19, "2027-07-13")]

# (day, vendor, document name, inline text or None to read data/project_alpha/<name>)
EVENTS = [
    (1, "TEST-VENDOR-B", "submittal_B_switchgear.pdf", None),
    (3, "TEST-VENDOR-D", "submittal_D_transformer.pdf", None),
    (5, "TEST-VENDOR-A", "quote_A_cable.pdf", None),
    (7, "TEST-VENDOR-E", "quote_E_genset.pdf", None),
    (9, "TEST-VENDOR-C", "warranty_C_generator.pdf", None),
    (12, "TEST-VENDOR-F", "email_F_reply.txt", None),
    (14, "TEST-VENDOR-E", "email_E_price.txt",
     "Following receipt of your order, the price of each generator set is revised\n"
     "to INR 22,500,000. Please confirm acceptance within 3 days."),
    (17, "TEST-VENDOR-D", "email_D_delivery.txt",
     "Delivery is now expected around late Q2 2027, subject to core availability\n"
     "from our winding subcontractor."),
]
