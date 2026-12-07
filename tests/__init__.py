import os

# старые тесты сверяют русские тексты, а на CI интерфейс Windows английский
os.environ["VOLYA_LANG"] = "ru"
