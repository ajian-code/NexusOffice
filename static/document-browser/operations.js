const operations = {
  trash: { method: "DELETE", suffix: "" },
  restore: { method: "POST", suffix: "/restore" },
  purge: { method: "DELETE", suffix: "/purge" },
};

async function apply(api, kind, file) {
  const { method, suffix } = operations[kind];
  try {
    await api(`/files/${file.id}${suffix}`, { method });
  } catch (error) {
    if (["NETWORK_ERROR", "INVALID_RESPONSE"].includes(error.code)) {
      // A lost response does not prove the mutation failed. Re-read authoritative state.
      try {
        const current = await api(`/files/${file.id}?includeDeleted=true`);
        if ((kind === "trash" && current.deletedAt != null) ||
            (kind === "restore" && current.deletedAt == null)) return;
      } catch { /* Keep an uncertain result; never infer success from a 404. */ }
      throw new Error("结果未确认，请刷新核对后重试；不会自动重复提交。");
    }
    throw error;
  }
}

export async function runOperations(api, kind, files, progress = () => {}) {
  const succeeded = [], failed = [], skipped = [];
  for (const file of files) {
    try {
      await apply(api, kind, file);
      succeeded.push(file);
    } catch (error) {
      const entry = { file, message: error.message };
      (["FILE_IN_USE", "SAVE_IN_PROGRESS"].includes(error.code) ? skipped : failed).push(entry);
    }
    progress(succeeded.length + failed.length + skipped.length, files.length);
  }
  return { succeeded, failed, skipped };
}
