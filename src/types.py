from typing import NewType

CommitHash = NewType("CommitHash", str)
MachineHash = NewType("MachineHash", str)
RunHash = NewType("RunHash", str)

BenchmarkId = NewType("BenchmarkId", int)
MachineId = NewType("MachineId", int)
OperationId = NewType("OperationId", int)
RunId = NewType("RunId", int)
ResultId = NewType("ResultId", int)
