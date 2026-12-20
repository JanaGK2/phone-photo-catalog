"""Example of the local rules file.

Copy this file to local_rules.py (which git ignores) and describe in your own words what
counts as sensitive for you. The text is inserted into the model prompt.
"""

# What the "sensitive-document" category covers.
SENSITIVE_DOCUMENT = "personal documents and screens with private account details"

# When the model should set is_sensitive = true.
IS_SENSITIVE = ("it shows personal documents, private account details, private messages or chats, "
                "legal or financial documents, or medical content")

# How the model should fill sensitive_visual: 'none', 'partial' or 'full'.
SENSITIVE_VISUAL = ("'none', 'partial' or 'full' for how much private body exposure is visible; "
                    "only real people count, not art or graphics.")

# Labels from the local detector (NudeNet) that should put a photo on the review list.
# See the NudeNet README for the label names. Empty = detector results are ignored.
DETECTOR_CLASSES = []
