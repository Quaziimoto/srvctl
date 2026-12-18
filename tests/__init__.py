import os
import sys

# Make the src-layout package importable under plain unittest discovery.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
