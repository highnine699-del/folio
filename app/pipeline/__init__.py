"""Pipeline engines: file intake, hashing and page probing.

Engines never import UI code and never show messages. Failures are raised as
FolioError types with a plain-language message and a retryable flag.
"""
