"""더블클릭으로 콘솔 창 없이 캐런 창 모드 실행 (python -m karen.main --gui 와 같음)."""
import sys

sys.argv[1:] = ["--gui", *sys.argv[1:]]

from karen.main import main  # noqa: E402

main()
